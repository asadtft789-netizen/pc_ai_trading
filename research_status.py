"""Read-only research health contract for the dashboard publisher."""
import json

from paper_store import get

CONSUMERS = ('closed_campaigns', 'experience', 'director', 'supervisor_outcomes')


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
    return dict(research_format=1, research_health=health,
                research_at=get(connection, 'research_at'),
                learning_sequence=int(get(connection, 'learning_consumed_seq', '0')),
                learning_progress=learning, consumer_status=consumers,
                tick_status=live.get('tick', {'state': 'unknown'}))
