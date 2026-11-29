"""Historical characterization of the pre-pilot private learning receiver."""
from pathlib import Path
from tempfile import TemporaryDirectory

from execution_transfer import Channel, stage
from learning_loop import digest
from paper_store import db, get, init, now, put
from research_memory import retrieve
from research_outcomes import receive_outcome


def run():
    with TemporaryDirectory() as root:
        parent = Path(root)
        source = init(parent / "supervisor.sqlite", role="supervisor")
        target = init(parent / "research.sqlite", role="research")
        account = digest("source-review-fixture")
        with db(source, True) as c:
            put(c, "writer_account_hash", account)
            put(c, "writer_generation", 4)
            owner = get(c, "operational_store_id")
        with db(target) as c:
            destination = get(c, "operational_store_id")
        channel = Channel("execution_fact", owner, destination, account, digest("scope-review-policy"),
                          4, 0, bytes(range(32)))

        def ingest(payload):
            at = payload.get("observed_at") or payload["fill_at"]
            with db(source, True) as c:
                packet = stage(c, channel, fact=digest(payload), event_at=at, published_at=now(),
                               routing_generation=2, payload=payload)
            return receive_outcome(target, channel, packet, origin="synthetic")

        buy = dict(type="fill", fill_id="first", client_order_id="entry", lot_id="lot", strategy="fixture",
                   symbol="AAPL", regime="trend_up", side="buy", quantity="0.010", price="100", fill_at=now())
        ingest(buy)
        ingest(dict(buy, type="fee", fee="0.009", observed_at=now(), fee_basis="estimated"))
        ingest(dict(buy, fill_id="exit", client_order_id="exit-order", regime="trend_down",
                    side="sell", price="104", fill_at=now()))
        with db(target) as c:
            fee_records, = c.execute("SELECT count(*) FROM experiment_records WHERE kind='supervisor_outcome_fee'").fetchone()
            wrong_scope = retrieve(c, "synthetic", "trend_down", "gross_episode/fixture")
            gross = wrong_scope[0]["evidence"][0]["facts"]["gross_usd"] if wrong_scope else None
        return fee_records, gross


def main():
    fees, wrong_scope = run()
    print(f"legacy characterization: estimated fee records={fees}, wrong-scope gross receipt={wrong_scope}")
    return int(bool(fees or wrong_scope))


if __name__ == "__main__":
    raise SystemExit(main())
