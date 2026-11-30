"""Cross-check stopped archival evidence against existing producer contracts."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from backup_sets import digest as file_digest
from equity_intake import BATCH as EQUITY_BATCH, BINDING, CURSOR
from experiment_store import needed, read
from replay_layout import BATCH as REPLAY_BATCH

KINDS = frozenset(("collector_calendar", "collector_history", "replay_catalog", "replay_tape",
                   "replay_source", "paper_confirmation", "paper_source", "permit", "policy",
                   "experimental_feature", "experimental_source"))


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def open_sealed(path):
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    connection.execute("PRAGMA trusted_schema=OFF")
    connection.execute("PRAGMA query_only=ON")
    return closing(connection)


def ensure_source(root, artifacts, pin, kind):
    require(isinstance(pin, str) and artifacts.get(pin) == kind, "missing independently pinned " + kind)
    return root / "artifacts" / pin


def collector_binding(c):
    row = c.execute("SELECT body FROM journal_state WHERE key='binding'").fetchone()
    require(row is not None, "collector generation is absent")
    return json.loads(row[0])


def verify_collector(root, artifacts, research):
    from market_data_collector import development_days, verify_journal

    journal = root / "collector.sqlite"
    result = verify_journal(journal, file_digest(journal))
    days = set()
    for pin, kind in artifacts.items():
        if kind == "collector_calendar":
            days.update(day.isoformat() for day in development_days(root / "artifacts" / pin, pin))
    with open_sealed(journal) as current:
        binding = collector_binding(current)
        state = dict(current.execute("SELECT key,body FROM journal_state"))
        pruned = json.loads(state.get("inbox_pruned_through", "0"))
        upper = json.loads(state.get("inbox_sequence", "0"))
        require(type(pruned) is int and type(upper) is int and 0 <= pruned <= upper <= 120_000,
                "collector cursor exceeds managed inventory bound")
        packets = {}

        def retain(c, before):
            for sequence, token, packet in c.execute("SELECT sequence,hash,packet FROM outbox WHERE sequence<=?", (before,)):
                body = json.loads(packet)
                require(token == sha256(packet).hexdigest() and body["session"] in days,
                        "collector packet is outside pinned publication records")
                require(sequence not in packets or packets[sequence] == token, "changed collector history")
                packets[sequence] = token

        for pin, kind in artifacts.items():
            if kind != "collector_history":
                continue
            prior = root / "artifacts" / pin
            verify_journal(prior, pin)
            with open_sealed(prior) as c:
                require(collector_binding(c) == binding, "collector history belongs to a different generation")
                retain(c, pruned)
        retain(current, upper)
        require(len(packets) == upper and all(1 <= key <= upper for key in packets),
                "collector publication history is incomplete")
        quote_projection = state.get("quote_projection")
        published = {seq for seq, in current.execute("SELECT sequence FROM outbox WHERE published=1")}
    present = set()
    for name, token in publications(root / "collector-inbox", binding, packets, quote_projection):
        if name.endswith(".json") and name[:-5].isdigit():
            sequence = int(name[:-5])
            require(packets[sequence] == token, "collector mailbox differs from its journal")
            present.add(sequence)
    next_cursor = research.execute("SELECT v FROM meta WHERE k=?", (CURSOR,)).fetchone()
    received = int(next_cursor[0]) if next_cursor else 0
    require(pruned <= received <= upper, "research inbox cursor is beyond collector coverage")
    require(not any(seq > received and seq not in present for seq in published),
            "unconsumed collector publication is missing")
    if received:
        bound = read(research, BINDING, "equity")
        require(bound and bound["source"] == binding["source"] and bound["origin"] == binding["origin"],
                "research consumed an unrelated collector stream")
    receipts = list(research.execute("SELECT id FROM experiment_records WHERE kind=?", (EQUITY_BATCH,)))
    require(len(receipts) == received, "research inbox prefix is incomplete")
    for seq in range(1, received + 1):
        receipt = needed(research, EQUITY_BATCH, str(seq))
        require(packets.get(seq) == receipt["sha256"], "research inbox receipt differs from collector source")
    return {"generation": binding["generation"], "source": binding["source"],
            "inbox_sequence": upper, "pruned_through": pruned, "received_through": received,
            "counts": result}


def publications(directory, binding, packets, quote_projection):
    identity = directory / "collector-identity.json"
    require(json.loads(identity.read_bytes()) == binding, "collector inbox identity differs")
    for path in sorted(directory.iterdir()):
        name = path.name
        if name in ("collector-identity.json", "quote-poll.json", "collector-status.json"):
            packet = json.loads(path.read_bytes())
            require(packet["generation"] == binding["generation"] and packet["source"] == binding["source"],
                    "collector inbox publication has the wrong binding")
            if name == "quote-poll.json":
                require(quote_projection is not None and packet == json.loads(quote_projection),
                        "collector quote projection differs from its committed journal")
        else:
            require(len(name) == 21 and name.endswith(".json") and name[:-5].isascii()
                    and name[:-5].isdigit() and int(name[:-5]) in packets,
                    "unexpected collector publication")
        yield name, file_digest(path)


def verify_replay(root, artifacts, research):
    from adaptive_episodes import checkpoint
    from experience_replay import APPLICATION_ID
    from experience_tape import restore_tape
    from learning_loop import digest
    from replay_catalog import Catalog, _eligible_tape
    from replay_scheduler import DELIVERED, _request_id
    from replay_verification import VERSION as PROOF, _journal

    journal = root / "experience.sqlite"
    catalogs = {}
    approved_archives = set()
    for pin, kind in artifacts.items():
        if kind != "replay_catalog":
            continue
        entries = Catalog(root / "artifacts" / pin, pin).entries()
        for archive, entry in entries.items():
            ensure_source(root, artifacts, archive, "replay_source")
            tape_path = ensure_source(root, artifacts, entry["tape"], "replay_tape")
            _eligible_tape(restore_tape(json.loads(tape_path.read_bytes())), entry)
            approved_archives.add(archive)
        catalogs[pin] = entries
    jobs = research.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='research_jobs'").fetchone()
    records = research.execute("SELECT id,state,request,result FROM research_jobs WHERE batch=?", (REPLAY_BATCH,)) if jobs else ()
    completed = queued = 0
    with open_sealed(journal) as c:
        require(c.execute("PRAGMA application_id").fetchone() == (APPLICATION_ID,), "invalid experience store identity")
        verify_replay_prefixes(c, approved_archives)
        for identity, state, body, outcome in records:
            request = json.loads(body)
            entries = catalogs.get(request["catalog"], {})
            entry = entries.get(request["archive"])
            require(identity == _request_id(request) and entry and entry["tape"] == request["tape"],
                    "replay queue lost a pinned catalog or source")
            if state != "completed":
                queued += state in ("queued", "running", "retry")
                continue
            proof = json.loads(outcome)
            experiment = proof["experiment"]
            declaration = c.execute("SELECT tape FROM replay_experiments WHERE id=?", (experiment,)).fetchone()
            require(declaration is not None and proof["version"] == PROOF and proof["request"] == digest(request)
                    and proof["tape"] == request["tape"], "replay terminal proof lacks matching experience")
            tape = restore_tape(json.loads(declaration[0]))
            maximum = sum(tick.cut is not None for tick in tape.ticks) * len(tape.symbols) * 3
            terminal = c.execute("SELECT seal FROM replay_steps WHERE experiment=? ORDER BY tick DESC LIMIT 1",
                                 (experiment,)).fetchone()
            root_hash, rows, _ = _journal(journal, experiment, len(tape.ticks), maximum)
            require((root_hash, rows, terminal) == (proof["journal"], proof["rows"], (proof["ending_seal"],)),
                    "replay journal differs from independently verified queue proof")
            prefix = checkpoint(research, experiment)
            require(0 <= prefix <= len(rows), "accepted replay prefix exceeds terminal coverage")
            delivered = read(research, DELIVERED, identity)
            verification = digest(proof)
            if delivered:
                require(delivered["experiment"] == experiment and delivered["verification"] == verification
                        and delivered["rows"] == prefix and delivered["state"] in ("delivered", "quarantined")
                        and (delivered["state"] != "delivered" or prefix == len(rows))
                        and (delivered["state"] != "quarantined" or delivered["journal"] == root_hash),
                        "replay delivery or quarantine differs from its accepted prefix")
            if prefix or delivered and delivered["state"] == "delivered":
                verify_delivery_prefix(research, experiment, request, verification, rows[:prefix])
            completed += 1
    return {"queued": queued, "completed": completed}


def verify_delivery_prefix(c, experiment, request, verification, prefix):
    from adaptive_episodes import RECEIPT, SCHEDULED
    from learning_loop import digest

    origin = "synthetic" if request["origin"] == "synthetic" else "retained_replay"
    stream = needed(c, SCHEDULED, experiment)
    require(stream == {"origin": origin, "archive": request["archive"], "replay_origin": request["origin"],
                       "scope": request["scope"], "verification": verification},
            "accepted replay stream differs from terminal verification")
    for sequence, (identity, content) in enumerate(prefix, 1):
        receipt = needed(c, RECEIPT, f"{experiment}/{sequence:020d}")
        entry = c.execute("SELECT origin,scope,source_id,facts FROM research_evidence WHERE id=?",
                          (receipt["evidence_id"],)).fetchone()
        require((receipt["source_id"], receipt["body_digest"]) == (identity, content)
                and entry and entry[:3] == (origin, request["scope"], digest([experiment, identity])),
                "accepted replay learning receipt is missing or changed")
        facts = json.loads(entry[3])
        require(facts["experiment_id"] == experiment and facts["source_episode_id"] == identity
                and facts["verification_id"] == verification and digest(facts["episode"]) == content,
                "accepted replay learning effect differs from terminal evidence")


def verify_replay_prefixes(c, archives):
    """Verify the stopped producer prefix, including work interrupted before its queue proof."""
    from learning_loop import digest

    experiments = c.execute("SELECT id,manifest,tape FROM replay_experiments")
    for ident, raw_manifest, raw_tape in experiments:
        manifest, tape = json.loads(raw_manifest), json.loads(raw_tape)
        require(digest(manifest) == ident and manifest["tape"] == digest(tape)
                and manifest["archive"] == tape["archive"] and tape["archive"] in archives,
                "experience declaration lost its approved source or identity")
        previous, count = ident, 0
        steps = c.execute("SELECT tick,previous,seal,result FROM replay_steps WHERE experiment=? ORDER BY tick", (ident,))
        for expected, (tick, predecessor, seal, result) in enumerate(steps):
            require(tick == expected and tick < len(tape["ticks"]) and predecessor == previous,
                    "incomplete replay checkpoint chain")
            rows = []
            for seq, row_id, body, checksum in c.execute("""SELECT sequence,identity,body,body_hash
                    FROM replay_evidence WHERE experiment=? AND tick=? ORDER BY sequence""", (ident, tick)):
                count += 1
                parsed = json.loads(body)
                require(seq == count and parsed["id"] == row_id and digest(parsed) == checksum,
                        "replay evidence prefix is incomplete or changed")
                rows.append(parsed)
            state = json.loads(result)
            require(state["evidence_count"] == count and digest([previous, tick, state, rows]) == seal,
                    "replay checkpoint seal differs from its evidence")
            previous = seal


def verify_paper(root, artifacts, research, supervisor):
    from learning_loop import digest
    from paper_confirmation import PaperConfirmation
    from research_outcomes import PAPER_CONFIRMATION, PAPER_REVOKED

    catalogs = {}
    for pin, kind in artifacts.items():
        if kind == "paper_confirmation":
            claims = PaperConfirmation(root / "artifacts" / pin, pin).entries()
            for claim in claims.values():
                ensure_source(root, artifacts, claim["source_sha256"], "paper_source")
            catalogs[pin] = {digest([supervisor, fact]): (fact, claim) for fact, claim in claims.items()}
    rows = 0
    for kind, key in research.execute("SELECT kind,id FROM experiment_records WHERE kind IN (?,?)",
                                      (PAPER_CONFIRMATION, PAPER_REVOKED)):
        entry = needed(research, kind, key)
        fact, retained = catalogs.get(entry["catalog"], {}).get(key, (None, {}))
        require(fact is not None, "paper effect lacks an independently retained catalog or fact identity")
        if kind == PAPER_CONFIRMATION:
            require(entry["claim"] == retained, "accepted paper claim differs from the retained catalog")
        else:
            require(fact == entry["fact"] and retained.get("state") == "revoked"
                    and retained.get("source_sha256") == entry["source_sha256"],
                    "paper revocation differs from the retained catalog")
        rows += 1
    return rows


def verify_experimental(root, artifacts):
    from collector_alpaca import instant
    from experimental_paper_authority import ATTEMPT, PERMIT, PROFILE, REVOKED, derive_feature
    from learning_loop import digest

    with open_sealed(root / "supervisor.sqlite") as c:
        collector_paths = [root / "collector.sqlite", *(root / "artifacts" / pin for pin, kind in artifacts.items()
                                                       if kind == "collector_history")]
        permits, attempts = {}, {}
        revoked = 0
        for kind, ident in c.execute("SELECT kind,id FROM experiment_records WHERE kind IN (?,?,?)",
                                     (PERMIT, ATTEMPT, REVOKED)):
            record = needed(c, kind, ident)
            if kind == REVOKED:
                artifact = json.loads(ensure_source(root, artifacts, record["pin"], "policy").read_bytes())
                require(artifact["profile"] == PROFILE and ident in artifact["permits"],
                        "experimental revocation differs from original authority")
                revoked += 1
                continue
            if kind == ATTEMPT:
                attempts[ident] = record
                continue
            permit = json.loads(ensure_source(root, artifacts, record["pin"], "permit").read_bytes())
            require(permit == record["body"] and digest(permit) == ident and permit["profile"] == PROFILE,
                    "experimental permit differs from original authority")
            qualification = json.loads(ensure_source(root, artifacts, permit["qualification"], "policy").read_bytes())
            require(all(qualification[k] == permit[k] for k in ("revision", "account", "risk", "collector",
                                                               "recovery_generation")),
                    "experimental qualification differs from permit")
            for pin in qualification["evidence"].values():
                ensure_source(root, artifacts, pin, "policy")
            permits[ident] = permit
        represented = set()
        for ident, side, symbol, manifest in c.execute("""SELECT i.id,i.side,i.symbol,l.manifest FROM intents i
                JOIN execution_limits l ON l.intent=i.id"""):
            execution = json.loads(manifest)
            if execution.get("profile") != PROFILE:
                continue
            permit = permits.get(execution["permit"])
            require(permit is not None, "experimental order has no retained permit")
            session = digest([PROFILE, permit["account"], permit["session"]])
            if side == "buy":
                require(attempts.get(session) == {"client_order_id": ident, "permit": execution["permit"]},
                        "experimental entry has no durable permit consumption")
                represented.add(session)
            feature = json.loads(ensure_source(root, artifacts, execution["feature_artifact"],
                                               "experimental_feature").read_bytes())
            require(feature["original"] == execution["original"]
                    and digest(derive_feature(feature, execution["feature_artifact"], symbol, permit))
                    == execution["feature"],
                    "experimental feature evidence differs from order")
            ensure_source(root, artifacts, execution["original"], "experimental_source")
            witness = execution["quote_witness"]
            expected = (witness["sequence"], instant(witness["event_at"]).value, witness["receipt"],
                        witness["payload_sha256"], witness["observation_sha256"], "observed")

            def includes_quote(path):
                with open_sealed(path) as journal:
                    binding = collector_binding(journal)
                    if any(binding[k] != permit["collector"][k] for k in ("source", "generation")):
                        return False
                    row = journal.execute("""SELECT o.sequence,o.event,o.receipt,r.payload,o.hash,m.quality
                        FROM quote_members m JOIN observations o ON m.observation=o.sequence
                        JOIN receipts r ON o.receipt=r.id WHERE m.poll=? AND m.symbol=?""",
                                          (witness["poll_receipt"], symbol)).fetchone()
                    return row == expected

            require(any(includes_quote(path) for path in collector_paths), "experimental quote receipt coverage missing")
        require(set(attempts) == represented and len(permits) == len(attempts),
                "experimental permit histories are incomplete")
    return {"attempts": len(attempts), "revocations": revoked} if attempts or revoked else None
