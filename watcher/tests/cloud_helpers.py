"""Helpers for multi-user tests against the Supabase emulator (Issue #157).

Per-user tables (Issue #156 onwards) carry a ``user_id`` and an RLS policy ``user_id = auth.uid()``.
These helpers state the property once so every per-user table is tested the same way.
"""
from watcher.devtools.cloudstack import user_id_for


def _rows(client, table, **params):
    resp = client.get(f"/{table}", params={"select": "*", **params})
    assert resp.status_code == 200, (table, resp.status_code, resp.text)
    return resp.json()


def assert_rows_isolated(sb, table, users, owner_column="user_id"):
    """Every user reads exactly their own rows of ``table`` (not a stranger's, not each other's), and
    the table is not empty for the test to mean anything. service_role (the laptop) reads them all."""
    everything = _rows(sb.rest(), table)
    owners = {row[owner_column] for row in everything}
    wanted = {user_id_for(email) for email in users}
    assert wanted <= owners, f"{table}: seed at least one row for every user ({wanted - owners} missing)"
    for email in users:
        mine = [r for r in everything if r[owner_column] == user_id_for(email)]
        with sb.rest(email) as client:
            seen = _rows(client, table)
        assert sorted(map(str, seen)) == sorted(map(str, mine)), f"{table}: {email} sees someone else's rows"


def assert_cannot_touch(sb, table, attacker, victim, patch, owner_column="user_id"):
    """``attacker`` can neither change, delete, nor re-assign ``victim``'s rows, nor insert a row for them."""
    victim_id = user_id_for(victim)
    before = [r for r in _rows(sb.rest(), table) if r[owner_column] == victim_id]
    assert before, f"{table}: seed a row for {victim}"
    with sb.rest(attacker) as client:
        params = {owner_column: f"eq.{victim_id}"}
        for call in (client.patch(f"/{table}", params=params, json=patch),
                     client.patch(f"/{table}", params=params, json={owner_column: user_id_for(attacker)}),
                     client.delete(f"/{table}", params=params)):
            # 404: this PostgREST answers so when no row is visible to the caller
            assert call.status_code in (200, 204, 401, 403, 404), (call.request.method, call.status_code, call.text)
            if call.status_code == 200:
                assert call.json() == [], f"{table}: {attacker} reached {victim}'s rows"
        forged = client.post(f"/{table}", json={**patch, owner_column: victim_id})
        assert not 200 <= forged.status_code < 300, (
            f"{table}: {attacker} inserted a row for {victim}", forged.status_code, forged.text)
    after = [r for r in _rows(sb.rest(), table) if r[owner_column] == victim_id]
    assert after == before, f"{table}: {victim}'s rows changed"
