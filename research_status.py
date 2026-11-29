"""Read-only research health contract for the dashboard publisher."""
import json

from paper_store import get
from research_signals import evaluate

CONSUMERS = ('closed_campaigns', 'experience', 'director', 'supervisor_outcomes')
SCOPES = ('trend_up', 'trend_down', 'range_quiet', 'vol_expansion', 'director', 'ingestion')


def report(connection, live=None):
    """Expose progress separately from process liveness and ledger access."""
    live = live or {}
    learning = live.get('learning', json.loads(get(connection, 'learning_progress', '{}')))
    if not isinstance(learning, dict):
        learning = {}
    consumers = {}
    for name in CONSUMERS:
        state = live.get(name)
        saved = json.loads(get(connection, 'research_consumer/' + name, '{}'))
        if isinstance(state, dict) and state.get('state') in ('store_unavailable', 'retry_pending', 'retry_wait'):
            consumers[name] = state
        else:
            consumers[name] = saved or {'state': 'unknown', 'status_persisted': False}
    if learning.get('state') == 'recovery_required':
        health = 'recovery_required'
    elif live.get('tick', {}).get('state') == 'store_unavailable' or any(
            state.get('state') == 'store_unavailable' for state in consumers.values()):
        health = 'store_unavailable'
    elif any(state.get('state') in ('retry_pending', 'retry_wait') for state in consumers.values()):
        health = 'consumer_retry'
    elif learning.get('missing_batch', 0) or learning.get('features_unavailable', 0):
        health = 'inputs_unavailable'
    else:
        health = 'observed' if learning.get('campaign') else 'unknown'
    scopes = json.loads(get(connection, 'research_scope_status', '{}'))
    scopes = {k: live[k] if k in live else scopes[k] for k in SCOPES if k in live or k in scopes}
    counts = dict(connection.execute("""SELECT kind,count(*) FROM experiment_records
        WHERE kind IN ('supervisor_learning_note','supervisor_learning_mirror') GROUP BY kind"""))
    accepted = counts.get('supervisor_learning_note', 0)
    mirrored = counts.get('supervisor_learning_mirror', 0)
    return dict(research_format=1, research_health=health, research_scopes=scopes,
                research_at=get(connection, 'research_at'),
                learning_sequence=int(get(connection, 'learning_consumed_seq', '0')),
                learning_progress=learning, consumer_status=consumers,
                learning_alerts=evaluate(connection, learning, consumers, scopes),
                outcome_receipts=dict(accepted=accepted, mirrored=mirrored, pending=accepted-mirrored),
                tick_status=live.get('tick', {'state': 'unknown'}))
