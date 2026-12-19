"""Recovery of original opt-outs across upgraded campaigns with no external calls."""

import json

from sqlalchemy import select
from engine import Engagement, Prospect, Reply, open_storage
from engine.storage.sqlite import storage_revisions, suppressions_table


def test_historical_optouts_survive_restart_without_suppressing_quotes(tmp_path):
    url = f"sqlite:///{tmp_path / 'past.sqlite'}"
    initial, _, _ = open_storage(url)
    for campaign, workspace in (("first", "a"), ("another", "a"), ("independent", "b")):
        initial.save_engagement(
            Engagement(id=campaign, customer_name="Example", offer="Notes", icp_description="Workshop"),
            tenant_id=workspace,
        )
        for i in range(6):
            initial.save_prospect(Prospect(
                id=f"{campaign}-{i}", engagement_id=campaign, email=f"person{i}@example.test",
                status="unsubscribed" if campaign == "first" and i == 0 else "new",
            ), tenant_id=workspace)
    historical = [
        ("objection", "Unsubscribe. Remove me from all lists and do not contact me again."),
        ("do_not_contact", "Thanks for handling this."),
        ("objection", "I have a question.\n> Please unsubscribe."),
        ("interested", "Yes, send the details.\nOn Tuesday, Mark wrote:\nUnsubscribe."),
        ("objection", "Do not unsubscribe me."),
    ]
    for i, (label, text) in enumerate(historical, 1):
        initial.save_reply(Reply(id=f"r{i}", engagement_id="first", prospect_id=f"first-{i}",
                                 job_id=None, classification=label, snippet=text))
    with initial._holder.conn() as c:
        # Recreate a pre-upgrade store. No durable evidence table was populated.
        c.execute(storage_revisions.delete())
        assert not c.execute(select(suppressions_table)).all()
    initial._holder.engine.dispose()

    stamps = []
    for _ in range(2):
        store, _, _ = open_storage(url)
        assert store.get_reply("r1").classification == "objection"
        for campaign, workspace in (("first", "a"), ("another", "a"), ("independent", "b")):
            data = json.loads(b"".join(store.campaign_export(campaign, workspace)))
            expected = {f"person{i}@example.test" for i in range(3)} if workspace == "a" else set()
            assert {s["email"] for s in data["suppressions"]} == expected
            assert {p["email"] for p in data["contacts"] if p["status"] == "unsubscribed"} == expected
        with store._holder.conn() as c:
            assert len(c.execute(select(storage_revisions)).all()) == 1
            stamps.append(c.execute(select(suppressions_table).order_by(suppressions_table.c.address)).all())
        store._holder.engine.dispose()
    assert len(stamps[0]) == 3 and stamps[0] == stamps[1]


def test_old_workspace_recovery_can_join_by_campaign_and_contact(tmp_path):
    """Do not rescan all of a campaign's replies for each imported contact."""
    from sqlalchemy import event, Engine, inspect

    url = f"sqlite:///{tmp_path / 'legacy.sqlite'}"
    store, _, _ = open_storage(url)
    with store._holder.conn() as c:
        c.execute(storage_revisions.delete())
        c.exec_driver_sql("DROP INDEX IF EXISTS ix_replies_campaign_prospect")
    store._holder.engine.dispose()

    observed = []

    def capture(connection, cursor, statement, params, context, many):
        if statement.startswith("SELECT ") and "replies.snippet" in statement:
            observed.extend(row[-1] for row in cursor.connection.execute("EXPLAIN QUERY PLAN " + statement, params))

    event.listen(Engine, "before_cursor_execute", capture)
    try:
        upgraded, _, _ = open_storage(url)
    finally:
        event.remove(Engine, "before_cursor_execute", capture)
    try:
        columns = [idx["column_names"] for idx in inspect(upgraded._holder.engine).get_indexes("replies")]
        assert ["engagement_id", "prospect_id"] in columns
        assert observed
        # A single scan of replies and primary-key joins is also valid.
        assert not any("SEARCH replies" in row and "engagement_id=?" in row
                       and "prospect_id=?" not in row for row in observed), observed
    finally:
        upgraded._holder.engine.dispose()
