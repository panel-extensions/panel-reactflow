"""Browser messages are checked against editable and the other interaction flags."""

import copy

import pytest

from panel_reactflow import ReactFlow

DROP_TYPE = "application/x-test"

EDIT_MESSAGES = {
    "drop": {"type": "drop", "drop_type": DROP_TYPE, "data": {"x": 1}, "position": {"x": 0, "y": 0}, "target": None},
    "sync": {
        "type": "sync",
        "nodes": [{"id": "n1", "position": {"x": 0, "y": 0}, "data": {"owner": "mallory"}}],
        "edges": [],
    },
    "node_moved": {"type": "node_moved", "node_id": "n1", "position": {"x": 500, "y": 500}},
    "edge_added": {"type": "edge_added", "edge": {"id": "e2", "source": "n2", "target": "n1"}},
    "node_deleted": {"type": "node_deleted", "node_id": "n1", "node_ids": ["n1"], "deleted_edges": ["e1"]},
    "edge_deleted": {"type": "edge_deleted", "edge_id": "e1", "edge_ids": ["e1"]},
    "group_toggled": {"type": "group_toggled", "node_id": "g", "collapsed": True},
    "editor_requested": {"type": "editor_requested", "node_id": "n1"},
}

# What Python sends back so the page drops a change it already shows.
UNDO_MESSAGES = {
    "drop": [],
    "sync": [{"type": "graph_resync"}],
    "node_moved": [{"type": "graph_resync"}],
    "edge_added": [{"type": "edge_rejected", "edge_id": "e2", "reason": "the flow is not editable"}],
    "node_deleted": [{"type": "graph_resync"}],
    "edge_deleted": [{"type": "graph_resync"}],
    "group_toggled": [{"type": "graph_resync"}],
    "editor_requested": [],
}


def _flow(**params):
    flow = ReactFlow(
        nodes=[
            {"id": "n1", "position": {"x": 0, "y": 0}, "data": {"owner": "alice"}},
            {"id": "n2", "position": {"x": 200, "y": 0}, "data": {}},
            {"id": "n3", "position": {"x": 400, "y": 0}, "data": {}},
        ],
        edges=[{"id": "e1", "source": "n1", "target": "n2"}],
        drop_types=[DROP_TYPE],
        **params,
    )
    flow.group_nodes(["n3"], group_id="g")
    return flow


def _record(flow):
    events, msgs = [], []
    flow.on("*", events.append)
    flow._send_msg = msgs.append
    return events, msgs


def _state(flow):
    return copy.deepcopy(flow.nodes), copy.deepcopy(flow.edges), copy.deepcopy(flow.selection)


@pytest.mark.parametrize("msg_type", list(EDIT_MESSAGES))
def test_edit_message_is_ignored_when_not_editable(msg_type):
    flow = _flow(editable=False)
    before = _state(flow)
    events, msgs = _record(flow)

    flow._handle_msg(copy.deepcopy(EDIT_MESSAGES[msg_type]))

    assert _state(flow) == before
    assert events == []
    assert msgs == UNDO_MESSAGES[msg_type]
    assert flow._requested_node_editors == {}


@pytest.mark.parametrize("msg_type", list(EDIT_MESSAGES))
def test_edit_message_is_applied_when_editable(msg_type):
    flow = _flow()
    before = _state(flow)
    events, msgs = _record(flow)

    flow._handle_msg(copy.deepcopy(EDIT_MESSAGES[msg_type]))

    assert _state(flow) != before or events or flow._requested_node_editors
    assert not [msg for msg in msgs if msg["type"] in ("graph_resync", "edge_rejected")]


def test_edit_is_ignored_after_editable_is_turned_off():
    flow = _flow()
    flow._handle_msg(EDIT_MESSAGES["edge_deleted"])
    assert flow.edges == []

    flow.editable = False
    flow._handle_msg(EDIT_MESSAGES["node_deleted"])
    assert {node["id"] for node in flow.nodes} == {"n1", "n2", "n3", "g"}


@pytest.mark.parametrize(
    "msg",
    [
        {"type": "node_clicked", "node_id": "n1"},
        {"type": "connection_refused", "source": "n1", "target": "n2"},
    ],
    ids=lambda msg: msg["type"],
)
def test_read_only_messages_still_emit_when_not_editable(msg):
    flow = _flow(editable=False)
    before = _state(flow)[:2]
    events, msgs = _record(flow)

    flow._handle_msg(dict(msg))

    assert _state(flow)[:2] == before
    assert events == [msg]
    assert msgs == []


@pytest.mark.parametrize("trigger, msg", [("hover", {"type": "edge_hovered", "edge_id": "e1"}), ("click", {"type": "edge_clicked", "edge_id": "e1"})])
def test_popup_messages_still_emit_when_not_editable(trigger, msg):
    flow = _flow(editable=False, popup_trigger=trigger)
    events, _ = _record(flow)
    flow._handle_msg(dict(msg))
    assert events == [msg]


def test_selection_still_works_when_not_editable():
    flow = _flow(editable=False)
    events, _ = _record(flow)

    flow._handle_msg({"type": "selection_changed", "nodes": ["n1"], "edges": ["e1"]})

    assert flow.selection == {"nodes": ["n1"], "edges": ["e1"]}
    assert [event["type"] for event in events] == ["selection_changed"]


def test_connection_validation_is_answered_when_not_editable():
    flow = _flow(editable=False)
    _, msgs = _record(flow)
    flow._handle_msg({"type": "connection_validation_requested", "request_id": 1, "node_id": "n1", "handle_id": None, "handle_type": "source"})
    assert msgs[0]["type"] == "connection_validation_result"


def test_selection_is_ignored_when_not_selectable():
    flow = _flow(selectable=False)
    events, _ = _record(flow)

    flow._handle_msg({"type": "selection_changed", "nodes": ["n1"], "edges": []})

    assert flow.selection == {"nodes": [], "edges": []}
    assert not any(node.get("selected") for node in flow.nodes)
    assert events == []


def test_edge_from_browser_is_rejected_when_connecting_is_disabled():
    flow = _flow(enable_connect=False)
    events, msgs = _record(flow)

    flow._handle_msg(EDIT_MESSAGES["edge_added"])

    assert [edge["id"] for edge in flow.edges] == ["e1"]
    assert events == []
    assert msgs == [{"type": "edge_rejected", "edge_id": "e2", "reason": "connecting is disabled"}]


@pytest.mark.parametrize("msg_type", ["node_deleted", "edge_deleted"])
def test_delete_from_browser_is_ignored_when_deleting_is_disabled(msg_type):
    flow = _flow(enable_delete=False)
    before = _state(flow)
    events, msgs = _record(flow)

    flow._handle_msg(EDIT_MESSAGES[msg_type])

    assert _state(flow) == before
    assert events == []
    assert msgs == [{"type": "graph_resync"}]


@pytest.mark.parametrize("drop_type", ["text/plain", "Files", None])
def test_drop_of_undeclared_type_is_ignored(drop_type):
    flow = _flow()
    events, _ = _record(flow)

    flow._handle_msg({**EDIT_MESSAGES["drop"], "drop_type": drop_type})

    assert events == []
