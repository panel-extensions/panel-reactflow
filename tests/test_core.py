"""Tests for ReactFlow model creation."""

import panel as pn
import param
import pytest
from bokeh.document import Document
from panel.io.state import state
from panel.pane import Markdown
from panel.viewable import Viewer
from panel_material_ui.theme import MaterialDesign

from panel_reactflow import Edge, EdgeType, Node, NodeType, ReactFlow


def test_reactflow_add_node_with_arbitrary_object(document, comm) -> None:
    """Test that arbitrary objects (e.g., HoloViews) work as node views via pn.panel().

    This addresses issue #13 where objects without __panel__() method
    (like HoloViews Curve objects) would raise AttributeError.
    """

    class MockPlot:
        """Mock object simulating HoloViews/hvplot objects (no __panel__ method)."""

        def __repr__(self):
            return "MockPlot(data)"

    flow = ReactFlow()
    mock_plot = MockPlot()
    flow.add_node({"id": "n1", "position": {"x": 0, "y": 0}, "label": "Plot Node", "data": {}, "view": mock_plot})

    # This should not raise AttributeError about '_models'
    # The object should be converted via pn.panel()
    _ = flow.get_root(document, comm=comm)
    assert len(flow.nodes) == 1
    assert flow.nodes[0]["id"] == "n1"


def test_view_idx_updates_on_remove_node(flow_model) -> None:
    flow = ReactFlow()
    flow.add_node({"id": "n1", "position": {"x": 0, "y": 0}, "data": {}, "view": Markdown("A")})
    flow.add_node({"id": "n2", "position": {"x": 1, "y": 1}, "data": {}, "view": Markdown("B")})
    flow.add_node({"id": "n3", "position": {"x": 2, "y": 2}, "data": {}})

    model = flow_model(flow)

    flow.remove_node("n1")

    remaining = {node["id"]: node for node in model.data.nodes}
    assert remaining["n2"]["data"]["view_idx"] == 0
    assert remaining["n3"]["data"].get("view_idx") is None


def test_removed_node_view_released_in_each_document() -> None:
    view = Markdown("Node view")
    flow = ReactFlow(nodes=[{"id": "a", "position": {"x": 0, "y": 0}, "data": {}, "view": view}])
    for doc in (Document(), Document()):
        doc.add_root(flow.get_root(doc))
    assert len(view._models) == 2

    flow.nodes = []

    assert not view._models


def test_replaced_view_and_canvas_cleanup() -> None:
    old, new = Markdown("Old"), Markdown("New")
    flow = ReactFlow(nodes=[{"id": "a", "view": old}]).clone()
    first, second = flow.get_root(Document()), flow.get_root(Document())

    flow.nodes = [{"id": "a", "view": new}]

    assert not old._models
    assert set(new._models) == {first.id, second.id}
    flow._cleanup(first)
    assert set(new._models) == {second.id}
    flow._cleanup(second)
    assert not new._models


def test_adding_and_removing_nodes_preserves_viewer_models(flow_model) -> None:
    class NodeViewer(Viewer):
        def __panel__(self):
            return Markdown(self.name)

    flow = ReactFlow(nodes=[{"id": "a", "view": NodeViewer(name="A")}])
    model = flow_model(flow)
    (first,) = model.data._views
    flow.add_node({"id": "b", "view": NodeViewer(name="B")})
    assert model.data._views[0] is first
    second = model.data._views[1]

    flow.remove_node("a")

    assert model.data._views == [second]
    assert model.data.nodes[0]["data"]["view_idx"] == 0


@pytest.mark.parametrize("mode", ["toolbar", "node"])
def test_removed_node_releases_editor(mode, flow_model) -> None:
    editor = Markdown("Editor")
    flow = ReactFlow(nodes=[{"id": "a"}], default_node_editor=lambda *args, **kwargs: editor, editor_mode=mode)
    model = flow_model(flow)
    if mode == "toolbar":
        flow._handle_msg({"type": "editor_requested", "node_id": "a"})
    assert len(editor._models) == 1

    flow.remove_node("a")

    assert not editor._models
    assert model.data._node_editor_views == []
    assert model.data._node_editor_ids == []


def test_reactflow_add_node_with_viewer(document, comm) -> None:
    """Test that Viewer objects with __panel__() method work as node views."""

    class MyViewer(Viewer):
        def __panel__(self):
            return Markdown("Hello from Viewer!")

    flow = ReactFlow()
    my_viewer = MyViewer()
    flow.add_node({"id": "n1", "position": {"x": 0, "y": 0}, "label": "Viewer Node", "data": {}, "view": my_viewer})

    # This should not raise AttributeError about '_models'
    _ = flow.get_root(document, comm=comm)
    assert len(flow.nodes) == 1
    assert flow.nodes[0]["id"] == "n1"


def test_reactflow_add_node_dynamically_creates_views(flow_model):
    flow = ReactFlow()
    model = flow_model(flow)
    assert model.children == [
        "_views",
        "_node_editor_views",
        "top_panel",
        "bottom_panel",
        "left_panel",
        "right_panel",
        "_context_menu",
        "_value_popup",
        "_selected_editor",
    ]

    flow.add_node({"id": "n1", "position": {"x": 0, "y": 0}, "label": "Viewer Node", "data": {}, "view": Markdown("foo")})

    assert len(model.data._views) == 1
    # Toolbar editors are only built once the frontend opens the toolbar.
    assert len(model.data._node_editor_views) == 0

    flow._handle_msg({"type": "editor_requested", "node_id": "n1"})

    assert len(model.data._node_editor_views) == 1
    assert model.data._node_editor_ids == ["n1"]


def test_bokeh_children_initialize_for_object_views_and_editors(flow_model) -> None:
    class ViewNode(Node):
        def __panel__(self):
            return Markdown("Node view content")

        def editor(self, data, schema, *, id, type, on_patch):
            return Markdown(f"Node editor {id}")

    class EditorEdge(Edge):
        def editor(self, data, schema, *, id, type, on_patch):
            return Markdown(f"Edge editor {id}")

    flow = ReactFlow(
        nodes=[
            ViewNode(id="n1", position={"x": 0, "y": 0}, data={}),
            {"id": "n2", "position": {"x": 150, "y": 0}, "data": {}},
        ],
        edges=[EditorEdge(id="e1", source="n1", target="n2", data={})],
        editor_mode="node",
    )

    model = flow_model(flow)
    assert model.children == [
        "_views",
        "_node_editor_views",
        "top_panel",
        "bottom_panel",
        "left_panel",
        "right_panel",
        "_context_menu",
        "_value_popup",
        "_selected_editor",
    ]
    assert len(model.data._views) == 1
    assert len(model.data._node_editor_views) == 2
    assert model.data._node_editor_ids == ["n1", "n2"]

    by_id = {node["id"]: node for node in model.data.nodes}
    assert by_id["n1"]["data"]["view_idx"] == 0
    assert by_id["n2"]["data"].get("view_idx") is None


def test_node_instance_views_are_built_once(flow_model) -> None:
    built = []

    class CountingNode(Node):
        def __panel__(self):
            built.append(self.id)
            return Markdown(f"View {self.id}")

    flow = ReactFlow(editor_mode="side")
    model = flow_model(flow)

    flow.nodes = [CountingNode(id=f"n{i}", position={"x": i * 100, "y": 0}) for i in range(5)]
    assert sorted(built) == [f"n{i}" for i in range(5)]
    assert len(model.data._views) == 5

    flow.add_node(CountingNode(id="n5", position={"x": 500, "y": 0}))
    assert built.count("n5") == 1
    assert len(model.data._views) == 6

    flow._handle_msg({"type": "selection_changed", "nodes": ["n1"], "edges": []})
    flow.patch_node_data("n2", {"value": 1})
    assert len(built) == 6


def test_node_views_are_searched_for_figures_once(flow_model, monkeypatch) -> None:
    from bokeh.model import Model
    from bokeh.plotting import figure

    from panel_reactflow.base import BK_FIGURE_CSS

    fig = figure(width=200, height=120)
    fig.line([0, 1], [0, 1])
    flow = ReactFlow(
        nodes=[
            {"id": "n1", "position": {"x": 0, "y": 0}, "data": {"a": 1}, "view": pn.pane.Bokeh(fig)},
            {"id": "n2", "position": {"x": 300, "y": 0}, "data": {"a": 2}, "view": Markdown("Text")},
        ],
        editor_mode="side",
    )
    model = flow_model(flow)
    figures = [m for m in model.data._views[0].references() if isinstance(m, type(fig))]
    assert figures and all(BK_FIGURE_CSS in f.stylesheets for f in figures)

    view_models = set(model.data._views)
    searched = []
    select = Model.select

    def counting_select(self, selector):
        if self in view_models:
            searched.append(self)
        return select(self, selector)

    monkeypatch.setattr(Model, "select", counting_select)
    flow._handle_msg({"type": "selection_changed", "nodes": ["n1"], "edges": []})
    flow._handle_msg({"type": "selection_changed", "nodes": ["n2"], "edges": []})
    assert model.data._selected_editor is not None
    assert searched == []


class _Config(param.Parameterized):
    x = param.Integer(default=1)


def test_updated_node_types_reach_model_as_descriptors(flow_model) -> None:
    flow = ReactFlow()
    model = flow_model(flow)
    synced = []
    model.data.on_change("node_types", lambda attr, old, new: synced.append(new))

    flow.node_types = {"a": NodeType(type="a", schema=_Config)}

    assert synced
    assert all(isinstance(value["a"], dict) for value in synced)
    assert "x" in model.data.node_types["a"]["schema"]["properties"]


def test_node_and_edge_types_updated_together(flow_model) -> None:
    flow = ReactFlow()
    model = flow_model(flow)

    flow.param.update(
        node_types={"a": NodeType(type="a", schema=_Config)},
        edge_types={"e": EdgeType(type="e", schema=_Config)},
    )

    assert isinstance(flow.node_types["a"], dict)
    assert isinstance(flow.edge_types["e"], dict)
    assert isinstance(model.data.node_types["a"], dict)
    assert isinstance(model.data.edge_types["e"], dict)


def test_design_wrapped_root_routes_updates_to_flow_model(document, flow_model) -> None:
    flow = ReactFlow(design=MaterialDesign)
    model = flow_model(flow)
    (ref,) = flow._models
    root = state._views[ref][1]

    assert root is not model
    assert root.data.__class__.__name__.startswith("MaterialWrapper")
    assert model.data.__class__.__name__.startswith("ReactFlow")

    sent = []
    document.callbacks.send_event = sent.append
    flow._send_msg({"type": "ping"})
    assert [event.model for event in sent] == [model]

    flow.nodes = [{"id": "n1", "position": {"x": 0, "y": 0}, "data": {}}]
    assert [node["id"] for node in model.data.nodes] == ["n1"]
