"""Tests for in-memory session store."""

from crosswalker.session import SessionStore


def test_create_and_get():
    store = SessionStore()
    sid = store.create()
    assert isinstance(sid, str) and len(sid) == 36  # UUID format
    data = store.get(sid)
    assert data is not None
    assert data == {}


def test_get_missing_returns_none():
    store = SessionStore()
    assert store.get("nonexistent") is None


def test_set_and_retrieve():
    store = SessionStore()
    sid = store.create()
    store.get(sid)["shapefile_gdf"] = "fake_gdf"
    assert store.get(sid)["shapefile_gdf"] == "fake_gdf"


def test_delete():
    store = SessionStore()
    sid = store.create()
    store.delete(sid)
    assert store.get(sid) is None
