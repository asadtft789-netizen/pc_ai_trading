"""Window-local equivalence of existing adaptive comparison revisions."""
from experiment_store import needed
from learning_loop import digest


def comparison_inputs(request):
    """Bind what is compared while excluding job, revision and planner IDs."""
    protocol = request["protocol"]
    facts = protocol.get("market_observation", {})
    fields = ("train_hash", "routing_hash", "receipt_hash", "development_window")
    if not facts.get("train_hash") or not facts.get("routing_hash"):
        # Older retained requests can only establish equality on their original input ID.
        observations = {"input": request["input_id"]}
    else:
        observations = {name: facts.get(name) for name in fields}
    return digest([request["origin"], request["scope"], request["experiment"], request["behavior"], observations,
                   protocol.get("start"), protocol.get("end"), protocol.get("symbols"),
                   protocol.get("risk"), protocol.get("endpoint")])


def seen_revision(conn, request):
    """Only suppress the same paired behavior on the same evidence window."""
    identity = comparison_inputs(request)
    candidates = conn.execute("""SELECT r.id FROM experiment_records r JOIN research_jobs j ON j.id=r.id
        WHERE r.kind='exploratory_registration' AND json_extract(r.body,'$.behavior')=?
        AND json_extract(r.body,'$.experiment')=? AND json_extract(r.body,'$.origin')=?
        AND json_extract(r.body,'$.scope')=?
        AND j.state IN ('queued','running','retry','completed')""",
                              (request["behavior"], request["experiment"], request["origin"],
                               request["scope"])).fetchall()
    return any(comparison_inputs(needed(conn, "exploratory_registration", key)) == identity
               for key, in candidates)
