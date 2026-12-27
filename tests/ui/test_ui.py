"""UI tests for ReactFlow using Playwright."""

import re
import runpy
import threading
import time
from pathlib import Path

import panel as pn
import panel.models.jsoneditor  # noqa
import param
import pytest
from panel.custom import Child, ReactComponent
from panel.tests.util import serve_component, wait_until

from panel_reactflow import Edge, EdgeSpec, EdgeType, JsonEditor, Node, NodeSpec, NodeType, ReactFlow

pytest.importorskip("playwright")

from playwright.sync_api import expect

pytestmark = pytest.mark.ui


_TASK_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["idle", "running"],
            "title": "Status",
        },
        "notes": {"type": "string", "title": "Notes"},
    },
}


def _make_flow(*, editor_mode="toolbar", include_edge=True):
    nodes = [
        NodeSpec(
            id="n1", position={"x": 0, "y": 0}, label="Start", data={"status": "idle", "notes": "Alpha"}, view=pn.pane.Markdown("Node view for start")
        ).to_dict(),
        NodeSpec(
            id="n2",
            position={"x": 260, "y": 60},
            label="End",
            data={"status": "running", "notes": "Beta"},
        ).to_dict(),
    ]
    edges = []
    if include_edge:
        edges = [
            EdgeSpec(
                id="e1",
                source="n1",
                target="n2",
                label="Edge A",
            ).to_dict()
        ]
    flow = ReactFlow(
        nodes=nodes,
        edges=edges,
        node_editors={"panel": JsonEditor},
        node_types={
            "panel": NodeType(type="panel", label="Panel", schema=_TASK_SCHEMA),
        },
        editor_mode=editor_mode,
        top_panel=[pn.pane.Markdown("Top panel content")],
        bottom_panel=[pn.pane.Markdown("Bottom panel content")],
        left_panel=[pn.pane.Markdown("Left panel content")],
        right_panel=[pn.pane.Markdown("Right panel content")],
        width=900,
        height=600,
    )
    return flow


def _node_locator(page, label):
    return page.locator(".react-flow__node").filter(has_text=label)


def _wait_for_viewport(page):
    """Wait until React Flow measured the nodes and the initial fitView settled.

    Drags resolve handle positions up front, so a fitView landing between
    resolving the handle and pressing the mouse turns the drag into a pan.
    """
    expect(page.locator(".react-flow__node").first).to_be_visible()
    viewport = page.locator(".react-flow__viewport")
    previous = None
    for _ in range(50):
        current = viewport.evaluate("el => el.style.transform")
        if current == previous:
            return
        previous = current
        page.wait_for_timeout(100)


def _edge_label_locator(page, label):
    return page.locator(".react-flow__edge-text").filter(has_text=label)


def _pane_locator(page):
    return page.locator(".react-flow__pane")


class ReactChild(ReactComponent):
    child = Child()
    render_count = param.Integer(default=0)

    _esm = """
    export function render({ model }) {
      model.render_count += 1
      return <button>{model.get_child('child')}</button>
    }"""


class CountingViewNode(Node):
    view_component = param.Parameter(default=None, precedence=-1)

    def __panel__(self):
        return self.view_component


def test_render_nodes_edges_labels_views_and_panels(page):
    flow = _make_flow(editor_mode="toolbar", include_edge=True)
    serve_component(page, flow)

    expect(page.locator(".react-flow > div > .react-flow")).to_be_visible()
    expect(page.locator(".react-flow__node")).to_have_count(2)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    expect(_node_locator(page, "Start")).to_have_count(1)
    expect(_node_locator(page, "End")).to_have_count(1)
    expect(_edge_label_locator(page, "Edge A")).to_have_count(1)

    expect(_node_locator(page, "Node view for start")).to_have_count(1)
    expect(page.locator(".react-flow__panel").filter(has_text="Top panel content")).to_have_count(1)
    expect(page.locator(".react-flow__panel").filter(has_text="Bottom panel content")).to_have_count(1)
    expect(page.locator(".react-flow__panel").filter(has_text="Left panel content")).to_have_count(1)
    expect(page.locator(".react-flow__panel").filter(has_text="Right panel content")).to_have_count(1)


def test_move_node_updates_python_state(page):
    flow = _make_flow()
    serve_component(page, flow)

    node = _node_locator(page, "Start")
    box = node.bounding_box()
    assert box is not None
    start_x = flow.nodes[0]["position"]["x"]
    start_y = flow.nodes[0]["position"]["y"]

    node.click(force=True)
    for _ in range(5):
        page.keyboard.press("ArrowRight")
    for _ in range(5):
        page.keyboard.press("ArrowDown")
    page.locator(".react-flow > div > .react-flow").click(force=True)

    def _moved():
        node_state = next(node for node in flow.nodes if node["id"] == "n1")
        pos = node_state["position"]
        return abs(pos["x"] - start_x) > 5 or abs(pos["y"] - start_y) > 5

    wait_until(_moved, timeout=8000)


def test_viewport_syncs_to_python(page):
    flow = _make_flow()
    flow.viewport = {"x": 0, "y": 0, "zoom": 1}
    serve_component(page, flow)

    pane = _pane_locator(page)
    box = pane.bounding_box()
    assert box is not None

    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 160, box["y"] + box["height"] / 2 + 90)
    page.mouse.up()

    def _viewport_updated():
        viewport = flow.viewport or {}
        return abs(viewport.get("x", 0)) > 1 or abs(viewport.get("y", 0)) > 1

    wait_until(_viewport_updated, timeout=8000)


def test_connecting_edge_updates_python(page):
    """Repeated drags without duplicate validation keep browser and Python edges in sync."""
    flow = _make_flow(include_edge=False)
    serve_component(page, flow)

    source_handle = _node_locator(page, "Start").locator(".react-flow__handle-right").first
    target_handle = _node_locator(page, "End").locator(".react-flow__handle-left").first

    source_handle.drag_to(target_handle)

    def _edge_added():
        return len(flow.edges) == 1 and flow.edges[0]["source"] == "n1" and flow.edges[0]["target"] == "n2"

    wait_until(_edge_added, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    source_handle.drag_to(target_handle)
    page.wait_for_timeout(300)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    assert len(flow.edges) == 1


def test_frontend_connection_validation_filters_targets(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="wrong", type="wrong", label="Wrong", position={"x": 260, "y": 0}).to_dict(),
            NodeSpec(id="right", type="right", label="Right", position={"x": 260, "y": 180}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=[{"id": "out", "type": "Text"}]),
            "wrong": NodeType(type="wrong", inputs=[{"id": "in", "type": "Number"}]),
            "right": NodeType(type="right", inputs=[{"id": "in", "type": "text", "maxConnections": 1}]),
        },
        connection_validation={"direction": True, "types": True, "capacity": True},
        width=750,
        height=500,
    )
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    wrong = _node_locator(page, "Wrong").locator(".react-flow__handle-left")
    right = _node_locator(page, "Right").locator(".react-flow__handle-left")

    source.drag_to(wrong)
    expect(page.locator(".react-flow__edge")).to_have_count(0)
    assert flow.edges == []

    source.drag_to(right)
    wait_until(lambda: len(flow.edges) == 1, timeout=8000)
    source.drag_to(right)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    assert len(flow.edges) == 1


def test_handles_are_placed_at_their_top(page):
    flow = ReactFlow(
        nodes=[NodeSpec(id="n", type="ports", label="Ports", position={"x": 0, "y": 0}).to_dict()],
        node_types={
            "ports": NodeType(
                type="ports",
                inputs=[{"id": "a", "top": 12}, {"id": "b", "top": "40%"}, "c"],
                outputs=[{"id": "x", "top": 30}],
            )
        },
        width=600,
        height=400,
    )
    serve_component(page, flow)
    node = _node_locator(page, "Ports")
    expect(node).to_be_visible()

    def centres():
        return node.evaluate(
            """(el) => {
              // Handles are placed within the node's border, like any absolute child.
              const zoom = el.getBoundingClientRect().height / el.offsetHeight;
              const top = el.getBoundingClientRect().top + el.clientTop * zoom;
              const out = {height: el.clientHeight};
              for (const h of el.querySelectorAll('.react-flow__handle')) {
                const r = h.getBoundingClientRect();
                out[h.dataset.handleid] = (r.top + r.height / 2 - top) / zoom;
              }
              return out;
            }"""
        )

    wait_until(lambda: abs(centres()["a"] - 12) < 1, page)
    placed = centres()
    assert abs(placed["x"] - 30) < 1
    assert abs(placed["b"] - placed["height"] * 0.4) < 1
    assert abs(placed["c"] - placed["height"] * 0.75) < 1


def _edge_end_y(page, edge_id):
    return page.locator(f'.react-flow__edge[data-id="{edge_id}"] .react-flow__edge-path').evaluate(
        """(path) => {
          const end = path.getPointAtLength(path.getTotalLength());
          return new DOMPoint(end.x, end.y).matrixTransform(path.getScreenCTM()).y;
        }"""
    )


def _handle_centre_y(page, label, handle_id):
    box = _node_locator(page, label).locator(f'.react-flow__handle[data-handleid="{handle_id}"]').bounding_box()
    return box["y"] + box["height"] / 2


def test_edges_follow_handles_placed_with_top_when_node_resizes(page):
    spacer = pn.Spacer(height=60, width=120)
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="a", type="ports", label="A", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="b", type="ports", label="B", position={"x": 300, "y": 0}, view=spacer).to_dict(),
        ],
        edges=[
            EdgeSpec(id="px", source="a", target="b", sourceHandle="x", targetHandle="near").to_dict(),
            EdgeSpec(id="pct", source="a", target="b", sourceHandle="x", targetHandle="far").to_dict(),
        ],
        node_types={
            "ports": NodeType(
                type="ports",
                inputs=[{"id": "near", "top": 20}, {"id": "far", "top": "80%"}],
                outputs=[{"id": "x", "top": 30}],
            )
        },
        width=700,
        height=500,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(2)

    def attached():
        return all(abs(_edge_end_y(page, edge) - _handle_centre_y(page, "B", handle)) < 1.5 for edge, handle in (("px", "near"), ("pct", "far")))

    wait_until(attached, page)
    before = _handle_centre_y(page, "B", "far")

    spacer.height = 200

    wait_until(lambda: _handle_centre_y(page, "B", "far") > before + 50, page)
    wait_until(attached, page)


def test_edges_follow_handles_moved_by_a_style_change(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="a", type="ports", label="A", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="b", type="ports", label="B", position={"x": 300, "y": 0}, style={"--port-top": "20px"}).to_dict(),
        ],
        edges=[EdgeSpec(id="e", source="a", target="b", sourceHandle="x", targetHandle="in").to_dict()],
        node_types={
            "ports": NodeType(
                type="ports",
                inputs=[{"id": "in", "top": "var(--port-top, 20px)"}],
                outputs=[{"id": "x", "top": 30}],
            )
        },
        width=700,
        height=500,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    def attached():
        return abs(_edge_end_y(page, "e") - _handle_centre_y(page, "B", "in")) < 1.5

    wait_until(attached, page)
    before = _handle_centre_y(page, "B", "in")

    # The node keeps its size, so only the style change can trigger a re-measure.
    flow.patch_node_props("b", {"style": {"--port-top": "60px"}})

    wait_until(lambda: _handle_centre_y(page, "B", "in") > before + 20, page)
    wait_until(attached, page)

    flow.patch_node_props("b", {"style": {"--port-top": "20px"}})

    wait_until(lambda: abs(_handle_centre_y(page, "B", "in") - before) < 1, page)
    wait_until(attached, page)


def test_edges_follow_handles_moved_by_a_class_change(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="a", type="ports", label="A", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="b", type="ports", label="B", position={"x": 300, "y": 0}).to_dict(),
        ],
        edges=[EdgeSpec(id="e", source="a", target="b", sourceHandle="x", targetHandle="in").to_dict()],
        node_types={
            "ports": NodeType(
                type="ports",
                inputs=[{"id": "in", "top": "var(--port-top, 20px)"}],
                outputs=[{"id": "x", "top": 30}],
            )
        },
        stylesheets=[".react-flow__node.moved { --port-top: 60px; }"],
        width=700,
        height=500,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    def attached():
        return abs(_edge_end_y(page, "e") - _handle_centre_y(page, "B", "in")) < 1.5

    wait_until(attached, page)
    before = _handle_centre_y(page, "B", "in")

    flow.patch_node_props("b", {"className": "moved"})

    wait_until(lambda: _handle_centre_y(page, "B", "in") > before + 20, page)
    wait_until(attached, page)


def test_style_changes_to_many_nodes_remeasure_in_one_batch(page):
    count = 12

    def nodes(top):
        return [
            NodeSpec(id=f"n{i}", type="ports", label=f"N{i:02d}", position={"x": 300 * (i % 2), "y": 80 * (i // 2)}, style={"--port-top": top}).to_dict()
            for i in range(count)
        ]

    flow = ReactFlow(
        nodes=nodes("20px"),
        edges=[EdgeSpec(id=f"e{i}", source=f"n{i}", target=f"n{i + 1}", targetHandle="in").to_dict() for i in range(0, count, 2)],
        node_types={"ports": NodeType(type="ports", inputs=[{"id": "in", "top": "var(--port-top, 20px)"}], outputs=["out"])},
        width=800,
        height=700,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(count // 2)
    page.evaluate("window.__panelReactflowRemeasures = []")

    flow.nodes = nodes("40px")

    def batches():
        return page.evaluate("window.__panelReactflowRemeasures")

    wait_until(lambda: sum(len(b) for b in batches()) >= count, page)
    page.wait_for_timeout(300)
    assert len(batches()) == 1
    assert sorted(batches()[0]) == sorted(f"n{i}" for i in range(count))
    for i in range(0, count, 2):
        wait_until(lambda i=i: abs(_edge_end_y(page, f"e{i}") - _handle_centre_y(page, f"N{i + 1:02d}", "in")) < 1.5, page)


def test_frontend_connection_validation_blocks_duplicates_and_cycles(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="a", type="step", label="A", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="b", type="step", label="B", position={"x": 260, "y": 0}).to_dict(),
        ],
        node_types={"step": NodeType(type="step", inputs=["in"], outputs=["out"])},
        connection_validation={"direction": True, "cycles": True, "duplicates": True},
        width=650,
        height=350,
    )
    refused = []
    flow.on("connection_refused", refused.append)
    serve_component(page, flow)
    output_a = _node_locator(page, "A").locator(".react-flow__handle-right")
    input_a = _node_locator(page, "A").locator(".react-flow__handle-left")
    output_b = _node_locator(page, "B").locator(".react-flow__handle-right")
    input_b = _node_locator(page, "B").locator(".react-flow__handle-left")

    output_a.drag_to(input_b)
    wait_until(lambda: len(flow.edges) == 1, timeout=8000)
    output_a.drag_to(input_b)
    output_b.drag_to(input_a)
    output_a.drag_to(input_a)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    assert len(flow.edges) == 1
    wait_until(lambda: len(refused) == 3, timeout=8000)
    assert [(e["source"], e["target"], e["reason"]) for e in refused] == [
        ("a", "b", "Connection already exists"),
        ("b", "a", "Connection would create a cycle"),
        ("a", "a", "Connection would create a cycle"),
    ]


def _assert_loop_above_node(page, node_label, edge_id):
    node_box = _node_locator(page, node_label).bounding_box()
    path_box = page.locator(f'.react-flow__edge[data-id="{edge_id}"] .react-flow__edge-path').bounding_box()
    assert path_box["height"] > node_box["height"] / 2
    assert path_box["y"] < node_box["y"] - 20
    assert path_box["x"] < node_box["x"] and path_box["x"] + path_box["width"] > node_box["x"] + node_box["width"]


def test_drawing_self_loop_renders_loop(page, tmp_path):
    flow = ReactFlow(
        nodes=[NodeSpec(id="a", type="step", label="A", position={"x": 0, "y": 0}).to_dict()],
        node_types={"step": NodeType(type="step", inputs=["in"], outputs=["out"])},
        connection_validation={"direction": True},
        width=500,
        height=350,
    )
    serve_component(page, flow)
    node = _node_locator(page, "A")
    node.locator(".react-flow__handle-right").drag_to(node.locator(".react-flow__handle-left"))

    wait_until(lambda: [(e["source"], e["target"]) for e in flow.edges] == [("a", "a")], timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    _assert_loop_above_node(page, "A", flow.edges[0]["id"])
    page.screenshot(path=tmp_path / "self_loop.png")


def test_programmatic_self_loops_render_with_labels(page, tmp_path):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="a", label="A", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="b", label="B", position={"x": 300, "y": 0}).to_dict(),
        ],
        edges=[
            EdgeSpec(id="loop1", source="a", target="a", label="Lateral").to_dict(),
            EdgeSpec(id="loop2", source="a", target="a", label="Second", type="smoothstep").to_dict(),
            EdgeSpec(id="ab", source="a", target="b").to_dict(),
        ],
        width=700,
        height=400,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(3)
    expect(page.locator(".rf-self-loop")).to_have_count(2)
    _assert_loop_above_node(page, "A", "loop1")
    _assert_loop_above_node(page, "A", "loop2")

    node_box = _node_locator(page, "A").bounding_box()
    first = _edge_label_locator(page, "Lateral").bounding_box()
    second = _edge_label_locator(page, "Second").bounding_box()
    assert first["y"] + first["height"] < node_box["y"]
    assert second["y"] < first["y"]
    page.screenshot(path=tmp_path / "self_loops_labels.png")


def test_self_loop_with_custom_edge_type_renders_loop(page):
    flow = ReactFlow(
        nodes=[NodeSpec(id="a", label="A", position={"x": 0, "y": 0}).to_dict()],
        edges=[EdgeSpec(id="loop", source="a", target="a", type="weighted", data={"weight": 1}).to_dict()],
        edge_types={"weighted": EdgeType(type="weighted", schema={"type": "object", "properties": {"weight": {"type": "number"}}})},
        width=500,
        height=350,
    )
    serve_component(page, flow)
    expect(page.locator(".rf-self-loop")).to_have_count(1)
    _assert_loop_above_node(page, "A", "loop")


def _polyline_self_intersects(points):
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    segments = list(zip(points, points[1:], strict=False))
    for i, (p1, p2) in enumerate(segments):
        for q1, q2 in segments[i + 2 :]:
            if p1 == q2:
                continue
            if cross(p1, p2, q1) * cross(p1, p2, q2) < 0 and cross(q1, q2, p1) * cross(q1, q2, p2) < 0:
                return True
    return False


_SELF_LOOP_JS = Path(__file__).resolve().parents[2] / "src" / "panel_reactflow" / "models" / "reactflow.jsx"


@pytest.mark.parametrize(
    "source, target",
    [
        # Same side, source below/right of target, which used to knot.
        (("right", 150, 160), ("right", 150, 40)),
        (("right", 150, 40), ("right", 150, 160)),
        (("top", 120, 0), ("top", 30, 0)),
        (("bottom", 30, 200), ("bottom", 30, 200)),
        # Adjacent sides on a tall node.
        (("right", 150, 100), ("top", 75, 0)),
        (("left", 0, 150), ("bottom", 75, 200)),
        (("bottom", 75, 200), ("right", 150, 100)),
        # Opposite sides.
        (("right", 150, 100), ("left", 0, 100)),
        (("bottom", 75, 200), ("top", 75, 0)),
    ],
)
def test_self_loop_path_stays_outside_node(page, source, target):
    source_js = _SELF_LOOP_JS.read_text()
    helpers = source_js[source_js.index("const SELF_LOOP_OFFSET") : source_js.index("const SelfLoopEdge")]
    page.set_content("<svg><path id='p'/></svg>")
    samples = page.evaluate(
        """([helpers, source, target]) => {
            const Position = {Left: "left", Right: "right", Top: "top", Bottom: "bottom"};
            const getSelfLoopPath = new Function("Position", helpers + "; return getSelfLoopPath;")(Position);
            const {path} = getSelfLoopPath({
                sourcePosition: source[0], sourceX: source[1], sourceY: source[2],
                targetPosition: target[0], targetX: target[1], targetY: target[2],
                bounds: {x: 0, y: 0, width: 150, height: 200},
            });
            const el = document.getElementById("p");
            el.setAttribute("d", path);
            const length = el.getTotalLength();
            return Array.from({length: 101}, (_, i) => {
                const p = el.getPointAtLength(length * i / 100);
                return [p.x, p.y];
            });
        }""",
        [helpers, source, target],
    )
    inside = [(x, y) for x, y in samples if 1 < x < 149 and 1 < y < 199]
    assert not inside
    # The loop must leave the node, not collapse onto its edge.
    assert max(max(-x, x - 150, -y, y - 200) for x, y in samples) > 20
    assert not _polyline_self_intersects(samples)


def test_frontend_validation_supports_multiple_ports_between_nodes(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="target", type="consumer", label="Target", position={"x": 260, "y": 0}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=["a", "b"]),
            "consumer": NodeType(type="consumer", inputs=["a", "b"]),
        },
        connection_validation={"direction": True, "duplicates": True},
        width=650,
        height=350,
    )
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    target = _node_locator(page, "Target").locator(".react-flow__handle-left")

    source.nth(0).drag_to(target.nth(0))
    wait_until(lambda: len(flow.edges) == 1, timeout=8000)
    source.nth(1).drag_to(target.nth(1))
    wait_until(lambda: len(flow.edges) == 2, timeout=8000)
    assert {edge["id"] for edge in flow.edges} == {"source->target", "source->target:1"}


def test_disabled_handle_end_is_not_highlighted_as_valid(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="sink", type="consumer", label="Sink", position={"x": 260, "y": 0}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=["out"], output_connectable_end=False),
            "consumer": NodeType(type="consumer", inputs=["in"], input_connectable_end=False),
        },
        connection_validation={"direction": True},
        width=650,
        height=350,
    )
    serve_component(page, flow)
    _wait_for_viewport(page)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    sink = _node_locator(page, "Sink").locator(".react-flow__handle-left")

    for origin, destination in ((source, sink), (sink, source)):
        box = origin.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2)
        expect(destination).to_have_class(re.compile("rf-handle-invalid"))
        hint = destination.get_attribute("title") or destination.get_attribute("data-tooltip")
        assert hint == "Handle cannot accept connections"
        page.mouse.up()


def test_python_connection_validation_filters_targets(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="wrong", type="consumer", label="Wrong", position={"x": 260, "y": 0}).to_dict(),
            NodeSpec(id="right", type="consumer", label="Right", position={"x": 260, "y": 180}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=["out"]),
            "consumer": NodeType(type="consumer", inputs=["in"]),
        },
        width=750,
        height=500,
    )
    flow.add_connection_validator(lambda payload, _flow: "Blocked by Python" if payload["target"] == "wrong" else None)
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    wrong = _node_locator(page, "Wrong").locator(".react-flow__handle-left")
    right = _node_locator(page, "Right").locator(".react-flow__handle-left")

    box = source.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2)
    expect(wrong).to_have_class(re.compile("rf-handle-invalid"))
    expect(right).to_have_class(re.compile("rf-handle-valid"))
    expect(wrong).to_have_attribute("data-tooltip", "Blocked by Python")
    page.mouse.up()

    source.drag_to(wrong)
    expect(page.locator(".react-flow__edge")).to_have_count(0)
    box = right.bounding_box()
    destination = source.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 - 25, box["y"] + box["height"] / 2)
    expect(source).to_have_class(re.compile("rf-handle-valid"))
    page.mouse.move(destination["x"] + destination["width"] / 2, destination["y"] + destination["height"] / 2)
    page.mouse.up()
    wait_until(lambda: len(flow.edges) == 1, timeout=8000)
    assert flow.edges[0]["source"] == "source" and flow.edges[0]["target"] == "right"


def test_dropping_onto_a_refusing_handle_reports_why(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="wrong", type="consumer", label="Wrong", position={"x": 260, "y": 0}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=["out"]),
            "consumer": NodeType(type="consumer", inputs=["in"]),
        },
        width=650,
        height=350,
    )
    flow.add_connection_validator(lambda payload: "Blocked by Python" if payload["target"] == "wrong" else None)
    refused = []
    flow.on("connection_refused", refused.append)
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    wrong = _node_locator(page, "Wrong").locator(".react-flow__handle-left")

    box = source.bounding_box()
    destination = wrong.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2)
    expect(wrong).to_have_class(re.compile("rf-handle-invalid"))
    page.mouse.move(destination["x"] + destination["width"] / 2, destination["y"] + destination["height"] / 2)
    page.mouse.up()

    wait_until(lambda: len(refused) == 1, timeout=8000)
    event = refused[0]
    assert (event["source"], event["sourceHandle"], event["target"], event["targetHandle"]) == ("source", "out", "wrong", "in")
    assert event["reason"] == "Blocked by Python"
    assert flow.edges == []

    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + 120, box["y"] + 200)
    page.mouse.up()
    page.wait_for_timeout(300)
    assert len(refused) == 1, "a drop onto the pane is not a refused connection"


def test_edge_rejected_by_python_after_drag_is_removed_from_browser(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="producer", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="right", type="consumer", label="Right", position={"x": 260, "y": 0}).to_dict(),
        ],
        node_types={
            "producer": NodeType(type="producer", outputs=["out"]),
            "consumer": NodeType(type="consumer", inputs=["in"]),
        },
        width=650,
        height=350,
    )
    state = {"block": False}
    flow.add_connection_validator(lambda payload: "Changed during drag" if state["block"] else None)
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    right = _node_locator(page, "Right").locator(".react-flow__handle-left")

    box = source.bounding_box()
    destination = right.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2)
    expect(right).to_have_class(re.compile("rf-handle-valid"))
    state["block"] = True
    page.mouse.move(destination["x"] + destination["width"] / 2, destination["y"] + destination["height"] / 2)
    page.mouse.up()

    expect(page.locator(".react-flow__edge")).to_have_count(0)
    assert flow.edges == []


def test_late_python_validation_reply_does_not_reopen_drag(page):
    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", label="Source", position={"x": 0, "y": 0}).to_dict(),
            NodeSpec(id="target", label="Target", position={"x": 260, "y": 0}).to_dict(),
        ],
        width=650,
        height=350,
    )

    completed = threading.Event()

    def validate(payload):
        if payload["target"] == "target":
            time.sleep(3.5)
            completed.set()

    flow.add_connection_validator(validate)
    serve_component(page, flow)
    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    target = _node_locator(page, "Target").locator(".react-flow__handle-left")
    origin = source.bounding_box()
    page.mouse.move(origin["x"] + origin["width"] / 2, origin["y"] + origin["height"] / 2)
    page.mouse.down()
    page.mouse.move(origin["x"] + origin["width"] / 2 + 25, origin["y"] + origin["height"] / 2)
    expect(page.locator(".rf-validation-status")).to_have_text("Connection validation timed out")
    wait_until(completed.is_set, timeout=8000)
    page.wait_for_timeout(300)
    expect(target).to_have_attribute("title", "Connection validation timed out", timeout=8000)
    destination = target.bounding_box()
    page.mouse.move(destination["x"] + destination["width"] / 2, destination["y"] + destination["height"] / 2)
    page.mouse.up()
    expect(page.locator(".react-flow__edge")).to_have_count(0)
    assert flow.edges == []


def test_connection_validation_demo(page):
    demo_path = Path(__file__).resolve().parents[2] / "examples" / "connection_validation.py"
    demo = runpy.run_path(str(demo_path))["demo"]
    serve_component(page, demo)
    _wait_for_viewport(page)

    source = _node_locator(page, "Source").locator(".react-flow__handle-right")
    number = _node_locator(page, "Number").locator(".react-flow__handle-right")
    transform = _node_locator(page, "Transform").locator(".react-flow__handle-left")
    publish = _node_locator(page, "Publish").locator(".react-flow__handle-left")

    def start_drag(handle):
        box = handle.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2 + 25, box["y"] + box["height"] / 2)

    start_drag(number)
    expect(transform).to_have_class(re.compile("rf-handle-invalid"))
    assert "Type mismatch" in transform.get_attribute("data-tooltip")
    page.mouse.up()

    start_drag(source)
    expect(publish).to_have_attribute("data-tooltip", "Publish requires text from Transform, not Source.")
    box = publish.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.up()
    assert demo._flow.edges == []

    start_drag(source)
    expect(transform).to_have_class(re.compile("rf-handle-valid"))
    box = transform.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.up()
    wait_until(lambda: len(demo._flow.edges) == 1, timeout=8000)
    expect(page.get_by_text("Connected: source.text to transform.text")).to_be_visible()


def test_selection_syncs_between_ui_and_python(page):
    flow = _make_flow()
    serve_component(page, flow)
    _wait_for_viewport(page)

    _node_locator(page, "Start").click(force=True)
    wait_until(lambda: "n1" in flow.selection["nodes"], timeout=8000)

    page.locator(".react-flow__edge-path").first.click(force=True)
    wait_until(lambda: "e1" in flow.selection["edges"], timeout=8000)


def test_quick_select_then_clear_reaches_python(page):
    # Clearing the selection before Python echoed the previous one back must
    # still be sent, rather than compared against the stale echo.
    flow = _make_flow()
    flow.param.update(sync_mode="debounce", debounce_ms=1500)
    serve_component(page, flow)
    _wait_for_viewport(page)

    node = _node_locator(page, "End").locator(".rf-node-label").bounding_box()
    pane = _pane_locator(page).bounding_box()
    page.mouse.click(node["x"] + node["width"] / 2, node["y"] + node["height"] / 2)
    page.mouse.click(pane["x"] + pane["width"] - 20, pane["y"] + pane["height"] - 20)
    expect(_node_locator(page, "End")).not_to_have_class(re.compile(r"\bselected\b"))

    page.wait_for_timeout(2500)
    assert flow.selection == {"nodes": [], "edges": []}


def test_selection_kept_when_view_remounts(page):
    # A dynamic tab renders a new view each time it is shown; that view must
    # not report its initial (empty) selection back to Python.
    flow = _make_flow()
    tabs = pn.Tabs(("Flow", flow), ("Other", pn.pane.Markdown("Other tab")), dynamic=True)
    serve_component(page, tabs)
    _wait_for_viewport(page)

    def remount():
        page.locator(".bk-tab", has_text="Other").click()
        expect(page.get_by_text("Other tab")).to_be_visible()
        page.locator(".bk-tab", has_text="Flow").click()
        _wait_for_viewport(page)

    _node_locator(page, "Start").click(force=True)
    wait_until(lambda: flow.selection == {"nodes": ["n1"], "edges": []}, timeout=8000)
    events = []
    flow.on("selection_changed", events.append)

    remount()
    expect(_node_locator(page, "Start")).to_have_class(re.compile(r"\bselected\b"))
    page.wait_for_timeout(500)
    assert flow.selection == {"nodes": ["n1"], "edges": []}
    assert events == []

    page.locator(".react-flow__edge-path").first.click(force=True)
    wait_until(lambda: flow.selection == {"nodes": [], "edges": ["e1"]}, timeout=8000)
    events.clear()

    remount()
    expect(page.locator(".react-flow__edge.selected")).to_have_count(1)
    expect(_node_locator(page, "Start")).not_to_have_class(re.compile(r"\bselected\b"))
    page.wait_for_timeout(500)
    assert flow.selection == {"nodes": [], "edges": ["e1"]}
    assert events == []

    pane = _pane_locator(page).bounding_box()
    page.mouse.click(pane["x"] + pane["width"] - 20, pane["y"] + pane["height"] - 20)
    wait_until(lambda: flow.selection == {"nodes": [], "edges": []}, timeout=8000)
    expect(page.locator(".react-flow__edge.selected")).to_have_count(0)


def test_selection_works_when_not_editable(page):
    flow = _make_flow()
    flow.editable = False
    serve_component(page, flow)
    _wait_for_viewport(page)

    _node_locator(page, "Start").click(force=True)
    wait_until(lambda: flow.selection["nodes"] == ["n1"], timeout=8000)
    expect(_node_locator(page, "Start")).to_have_class(re.compile(r"\bselected\b"))

    page.keyboard.press("Backspace")
    page.wait_for_timeout(300)
    assert [node["id"] for node in flow.nodes] == ["n1", "n2"]
    expect(_node_locator(page, "Start").get_by_label("Show node toolbar")).to_have_count(0)

    page.locator(".react-flow__edge-path").first.click(force=True)
    wait_until(lambda: flow.selection["edges"] == ["e1"], timeout=8000)
    expect(page.locator(".jsoneditor")).to_have_count(0)


def _readonly_spec_flow():
    return ReactFlow(
        nodes=[
            NodeSpec(id="n1", position={"x": 0, "y": 0}, label="Start").to_dict(),
            NodeSpec(id="n2", position={"x": 260, "y": 60}, label="End").to_dict(),
        ],
        edges=[EdgeSpec(id="e1", source="n1", target="n2").to_dict()],
        editable=False,
        width=900,
        height=600,
    )


def _node_transforms(page):
    return [page.locator(f'.react-flow__node[data-id="{node_id}"]').evaluate("el => el.style.transform") for node_id in ("n1", "n2")]


def _python_positions(flow):
    return [dict(node["position"]) for node in flow.nodes]


def test_not_editable_spec_nodes_do_not_move(page):
    flow = _readonly_spec_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__controls-interactive")).to_have_count(0)
    start = _node_locator(page, "Start")
    transforms, positions = _node_transforms(page), _python_positions(flow)

    start.click(force=True)
    wait_until(lambda: flow.selection["nodes"] == ["n1"], timeout=8000)
    for _ in range(5):
        page.keyboard.press("ArrowRight")

    pane = page.locator(".react-flow__pane").bounding_box()
    page.keyboard.down("Shift")
    page.mouse.move(pane["x"] + 5, pane["y"] + 5)
    page.mouse.down()
    page.mouse.move(pane["x"] + pane["width"] - 5, pane["y"] + pane["height"] - 5, steps=10)
    page.mouse.up()
    page.keyboard.up("Shift")
    wait_until(lambda: flow.selection["nodes"] == ["n1", "n2"], timeout=8000)
    for _ in range(5):
        page.keyboard.press("ArrowDown")

    box = start.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + 150, box["y"] + 150, steps=10)
    page.mouse.up()

    page.wait_for_timeout(500)
    assert _node_transforms(page) == transforms
    assert _python_positions(flow) == positions


def test_making_flow_editable_restores_dragging_and_editors(page):
    flow = _make_flow()
    flow.editable = False
    serve_component(page, flow)
    start = _node_locator(page, "Start")
    expect(start).not_to_have_class(re.compile(r"\bdraggable\b"))
    expect(start.get_by_label("Show node toolbar")).to_have_count(0)

    flow.editable = True
    expect(start).to_have_class(re.compile(r"\bdraggable\b"))
    expect(start.get_by_label("Show node toolbar")).to_have_count(1)

    box = start.locator(".rf-node-label").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + 150, box["y"] + 150, steps=10)
    page.mouse.up()
    wait_until(lambda: flow.nodes[0]["position"]["x"] > 10, timeout=8000)


def test_patch_node_props_cannot_make_read_only_node_draggable(page):
    flow = _readonly_spec_flow()
    serve_component(page, flow)
    start = _node_locator(page, "Start")
    expect(start).not_to_have_class(re.compile(r"\bdraggable\b"))

    flow.patch_node_props("n1", {"draggable": True, "style": {"opacity": 0.5}})
    expect(start).to_have_css("opacity", "0.5")
    expect(start).not_to_have_class(re.compile(r"\bdraggable\b"))


def test_selection_disabled_when_not_selectable(page):
    flow = _make_flow()
    flow.selectable = False
    serve_component(page, flow)

    _node_locator(page, "Start").click(force=True)
    page.wait_for_timeout(300)
    assert flow.selection["nodes"] == []
    expect(_node_locator(page, "Start")).not_to_have_class(re.compile(r"\bselected\b"))


def test_disabling_selectable_clears_selection(page):
    flow = _make_flow()
    serve_component(page, flow)
    _wait_for_viewport(page)

    _node_locator(page, "Start").click(force=True)
    wait_until(lambda: flow.selection["nodes"] == ["n1"], timeout=8000)
    events = []
    flow.on("selection_changed", events.append)
    flow.selectable = False
    expect(_node_locator(page, "Start")).not_to_have_class(re.compile(r"\bselected\b"))
    page.wait_for_timeout(500)
    assert flow.selection == {"nodes": [], "edges": []}
    assert len(events) == 1

    flow.selectable = True
    _node_locator(page, "End").click(force=True)
    wait_until(lambda: flow.selection["nodes"] == ["n2"], timeout=8000)
    assert len(events) == 2


def test_selection_changed_emitted_in_debounce_mode(page):
    flow = _make_flow()
    flow.sync_mode = "debounce"
    events = []
    flow.on("selection_changed", events.append)
    serve_component(page, flow)
    _wait_for_viewport(page)

    _node_locator(page, "Start").click(force=True)
    wait_until(lambda: len(events) == 1, timeout=8000)
    _node_locator(page, "End").click(force=True)
    wait_until(lambda: len(events) == 2, timeout=8000)
    assert [event["nodes"] for event in events] == [["n1"], ["n2"]]


def test_patch_node_and_edge_labels_update_ui(page):
    flow = _make_flow()
    serve_component(page, flow)

    flow.nodes = [{**node, "label": "Start patched"} if node["id"] == "n1" else node for node in flow.nodes]
    flow.edges = [{**edge, "label": "Edge patched"} if edge["id"] == "e1" else edge for edge in flow.edges]

    expect(_node_locator(page, "Start patched")).to_have_count(1)
    expect(_edge_label_locator(page, "Edge patched")).to_have_count(1)


def _instance_flow():
    nodes = [
        Node(id="n1", position={"x": 0, "y": 0}, label="Start"),
        Node(id="n2", position={"x": 260, "y": 60}, label="End"),
    ]
    edges = [Edge(id="e1", source="n1", target="n2", label="Edge A")]
    flow = ReactFlow(nodes=nodes, edges=edges, width=900, height=600)
    return flow, nodes, edges


def _edge_style(page, prop):
    return page.locator(".react-flow__edge-path").first.evaluate(f"el => getComputedStyle(el).{prop}")


def _node_style(page, label, prop):
    return _node_locator(page, label).first.evaluate(f"el => getComputedStyle(el).{prop}")


def test_base_param_assignment_updates_ui(page):
    """Regression test for panel-multi#60.

    Assigning a base ``Node``/``Edge`` param on a live instance must reach the
    browser immediately, without reassigning ``flow.nodes``/``flow.edges``.
    """
    flow, nodes, edges = _instance_flow()
    serve_component(page, flow)
    expect(_node_locator(page, "Start")).to_have_count(1)

    nodes[0].label = "Start patched"
    edges[0].label = "Edge patched"
    edges[0].style = {"strokeWidth": 6}

    expect(_node_locator(page, "Start patched")).to_have_count(1)
    expect(_edge_label_locator(page, "Edge patched")).to_have_count(1)
    wait_until(lambda: _edge_style(page, "strokeWidth") == "6px", timeout=8000)


def test_edge_type_assignment_updates_ui(page):
    flow, _nodes, edges = _instance_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    edges[0].type = "step"

    expect(page.locator(".react-flow__edge-step")).to_have_count(1)


def test_style_assignment_cleared_by_none(page):
    flow, nodes, edges = _instance_flow()
    serve_component(page, flow)

    edges[0].style = {"strokeWidth": 6}
    wait_until(lambda: _edge_style(page, "strokeWidth") == "6px", timeout=8000)

    edges[0].style = None
    wait_until(lambda: _edge_style(page, "strokeWidth") != "6px", timeout=8000)

    nodes[0].style = {"opacity": 0.5}
    wait_until(lambda: _node_style(page, "Start", "opacity") == "0.5", timeout=8000)

    nodes[0].style = None
    wait_until(lambda: _node_style(page, "Start", "opacity") == "1", timeout=8000)


def test_class_name_assignment_updates_ui(page):
    flow, nodes, _edges = _instance_flow()
    serve_component(page, flow)

    nodes[0].className = "custom-node"

    expect(_node_locator(page, "Start")).to_have_class(re.compile(r"custom-node"))

    # A full re-serialization must not drop the declared class again.
    flow.nodes = list(flow.nodes)
    expect(_node_locator(page, "Start")).to_have_class(re.compile(r"custom-node"))


def test_patch_props_moves_node(page):
    flow, _nodes, _edges = _instance_flow()
    serve_component(page, flow)

    flow.patch_node_props("n1", {"position": {"x": 400, "y": 200}})

    wait_until(
        lambda: "translate(400px, 200px)" in _node_locator(page, "Start").first.get_attribute("style"),
        timeout=8000,
    )


def test_programmatic_add_remove_nodes_edges(page):
    flow = _make_flow()
    serve_component(page, flow)

    flow.add_node(
        NodeSpec(
            id="n3",
            position={"x": 520, "y": 140},
            label="New Node",
            data={"status": "idle", "notes": "Gamma"},
        )
    )
    flow.add_edge(EdgeSpec(id="e2", source="n2", target="n3", label="Edge B"))

    expect(_node_locator(page, "New Node")).to_have_count(1)
    expect(_edge_label_locator(page, "Edge B")).to_have_count(1)

    flow.remove_edge("e2")
    flow.remove_node("n3")

    expect(_node_locator(page, "New Node")).to_have_count(0)
    expect(_edge_label_locator(page, "Edge B")).to_have_count(0)


def test_delete_node_reindexes_views(page):
    nodes = [
        NodeSpec(
            id="n1",
            position={"x": 0, "y": 0},
            label="Node A",
            data={},
        ).to_dict()
        | {"view": pn.pane.Markdown("View A")},
        NodeSpec(
            id="n2",
            position={"x": 260, "y": 60},
            label="Node B",
            data={},
        ).to_dict()
        | {"view": pn.pane.Markdown("View B")},
        NodeSpec(
            id="n3",
            position={"x": 520, "y": 120},
            label="Node C",
            data={},
        ).to_dict(),
    ]
    flow = ReactFlow(nodes=nodes, width=900, height=600)
    serve_component(page, flow)

    expect(_node_locator(page, "View A")).to_have_count(1)
    expect(_node_locator(page, "View B")).to_have_count(1)

    _node_locator(page, "Node A").click(force=True)
    page.keyboard.press("Backspace")

    wait_until(lambda: all(node["id"] != "n1" for node in flow.nodes), timeout=8000)

    expect(_node_locator(page, "View A")).to_have_count(0)
    expect(_node_locator(page, "Node B").filter(has_text="View B")).to_have_count(1)


@pytest.mark.parametrize("key", ["Backspace", "Delete"])
def test_deletes_node(page, key):
    flow = _make_flow()
    serve_component(page, flow)

    _node_locator(page, "Start").click(force=True)
    page.keyboard.press(key)

    wait_until(lambda: all(node["id"] != "n1" for node in flow.nodes), timeout=8000)
    expect(_node_locator(page, "Start")).to_have_count(0)


@pytest.mark.parametrize("key", ["Backspace", "Delete"])
def test_deletes_edge(page, key):
    flow = _make_flow()
    serve_component(page, flow)

    page.locator(".react-flow__edge-path").first.click(force=True)
    page.keyboard.press(key)

    wait_until(lambda: len(flow.edges) == 0, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(0)


def _make_read_only_in_python_only(flow):
    # The page still treats the flow as editable, as it does when ``editable``
    # is turned off while one of its edits is on the way to Python.
    with param.discard_events(flow):
        flow.editable = False


def _record_refusals(flow):
    refused = []
    refuse = flow._refuse_msg

    def record(msg, reason):
        refuse(msg, reason)
        refused.append(msg["type"])

    flow._refuse_msg = record
    return refused


def test_refused_deletes_are_restored_in_the_browser(page):
    flow = _make_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    refused = _record_refusals(flow)
    _make_read_only_in_python_only(flow)

    page.locator(".react-flow__edge-path").first.click(force=True)
    page.keyboard.press("Delete")
    wait_until(lambda: "edge_deleted" in refused, page)
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    _node_locator(page, "Start").click(force=True)
    page.keyboard.press("Delete")
    wait_until(lambda: "node_deleted" in refused, page)
    expect(_node_locator(page, "Start")).to_have_count(1)
    expect(page.locator(".react-flow__edge")).to_have_count(1)
    assert [node["id"] for node in flow.nodes] == ["n1", "n2"]
    assert [edge["id"] for edge in flow.edges] == ["e1"]


def test_refused_move_is_undone_in_the_browser(page):
    flow = _make_flow()
    serve_component(page, flow)
    node = _node_locator(page, "Start")
    expect(node).to_have_count(1)
    transform = node.evaluate("el => el.style.transform")
    refused = _record_refusals(flow)
    _make_read_only_in_python_only(flow)

    node.click(force=True)
    for _ in range(5):
        page.keyboard.press("ArrowRight")
    page.locator(".react-flow > div > .react-flow").click(force=True)

    wait_until(lambda: "node_moved" in refused, page)
    wait_until(lambda: node.evaluate("el => el.style.transform") == transform, timeout=8000)
    assert flow.nodes[0]["position"] == {"x": 0, "y": 0}


def test_refused_edit_keeps_earlier_moves_and_patches(page):
    flow = _make_flow()
    serve_component(page, flow)
    node = _node_locator(page, "Start")
    expect(node).to_have_count(1)

    node.click(force=True)
    for _ in range(5):
        page.keyboard.press("ArrowRight")
    page.locator(".react-flow > div > .react-flow").click(force=True)
    wait_until(lambda: flow.nodes[0]["position"]["x"] > 5, page)
    moved = node.evaluate("el => el.style.transform")
    flow.patch_edge_props("e1", {"label": "Patched"})
    expect(_edge_label_locator(page, "Patched")).to_have_count(1)

    refused = _record_refusals(flow)
    _make_read_only_in_python_only(flow)
    page.locator(".react-flow__edge-path").first.click(force=True)
    page.keyboard.press("Delete")
    wait_until(lambda: "edge_deleted" in refused, page)

    expect(page.locator(".react-flow__edge")).to_have_count(1)
    expect(_edge_label_locator(page, "Patched")).to_have_count(1)
    expect(_edge_label_locator(page, "Edge A")).to_have_count(0)
    assert node.evaluate("el => el.style.transform") == moved


def test_python_remove_node_reindexes_views(page):
    nodes = [
        NodeSpec(
            id="n1",
            position={"x": 0, "y": 0},
            label="Node A",
            data={},
        ).to_dict()
        | {"view": pn.pane.Markdown("View A")},
        NodeSpec(
            id="n2",
            position={"x": 260, "y": 60},
            label="Node B",
            data={},
        ).to_dict()
        | {"view": pn.pane.Markdown("View B")},
        NodeSpec(
            id="n3",
            position={"x": 520, "y": 120},
            label="Node C",
            data={},
        ).to_dict(),
    ]
    flow = ReactFlow(nodes=nodes, width=900, height=600)
    serve_component(page, flow)

    expect(_node_locator(page, "View A")).to_have_count(1)
    expect(_node_locator(page, "View B")).to_have_count(1)

    flow.remove_node("n1")

    wait_until(lambda: all(node["id"] != "n1" for node in flow.nodes), timeout=8000)

    expect(_node_locator(page, "View A")).to_have_count(0)
    expect(_node_locator(page, "Node B").filter(has_text="View B")).to_have_count(1)


def test_editor_renders_in_toolbar_mode(page):
    flow = _make_flow(editor_mode="toolbar")
    serve_component(page, flow)

    _node_locator(page, "Start").get_by_label("Show node toolbar").click()
    expect(page.locator(".jsoneditor").nth(0)).to_be_visible()
    expect(page.locator(".jsoneditor").nth(1)).not_to_be_visible()


def test_editor_renders_in_node_mode(page):
    flow = _make_flow(editor_mode="node")
    serve_component(page, flow)

    expect(page.locator(".jsoneditor").nth(0)).to_be_visible()
    expect(page.locator(".jsoneditor").nth(1)).to_be_visible()


def test_editor_renders_in_side_mode(page):
    flow = _make_flow(editor_mode="side")
    serve_component(page, flow)

    _node_locator(page, "Start").click()
    expect(page.locator(".jsoneditor").nth(0)).to_be_visible()


def test_selecting_edge_without_editor_does_not_open_editor(page):
    flow = _make_flow()
    serve_component(page, flow)

    page.locator(".react-flow__edge-path").first.click(force=True)
    wait_until(lambda: "e1" in flow.selection["edges"], timeout=8000)
    expect(page.locator(".react-flow__edge.selected")).to_have_count(1)
    expect(page.locator(".jsoneditor:visible")).to_have_count(0)


def test_selecting_edge_with_default_editor_opens_editor(page):
    flow = _make_flow()
    flow.default_edge_editor = JsonEditor
    serve_component(page, flow)

    page.locator(".react-flow__edge-path").first.click(force=True)
    wait_until(lambda: "e1" in flow.selection["edges"], timeout=8000)
    expect(page.locator(".jsoneditor:visible")).to_have_count(1)


def test_node_toolbar_hidden_when_not_editable(page):
    flow = _make_flow(editor_mode="toolbar")
    flow.editable = False
    serve_component(page, flow)

    expect(_node_locator(page, "Start")).to_have_count(1)
    expect(_node_locator(page, "Start").get_by_label("Show node toolbar")).to_have_count(0)


def test_node_toolbar_closes_when_editable_disabled(page):
    flow = _make_flow(editor_mode="toolbar")
    serve_component(page, flow)

    _node_locator(page, "Start").get_by_label("Show node toolbar").click()
    expect(page.locator(".jsoneditor:visible")).to_have_count(1)
    flow.editable = False
    # Python also detaches the editor, so only the gear disappearing shows
    # that the page applied ``editable=False``.
    expect(page.locator(".rf-node-toolbar-button")).to_have_count(0)
    expect(page.locator(".jsoneditor:visible")).to_have_count(0)
    flow.editable = True
    expect(_node_locator(page, "Start").get_by_label("Show node toolbar")).to_have_count(1)
    expect(page.locator(".jsoneditor:visible")).to_have_count(0)


def test_delete_node_does_not_rerender_surviving_node_views(page):
    view_a = ReactChild(child=pn.pane.Markdown("View A"))
    view_b = ReactChild(child=pn.pane.Markdown("View B"))
    view_c = ReactChild(child=pn.pane.Markdown("View C"))
    flow = ReactFlow(
        nodes=[
            CountingViewNode(id="n1", position={"x": 0, "y": 0}, label="Node A", view_component=view_a),
            CountingViewNode(id="n2", position={"x": 260, "y": 60}, label="Node B", view_component=view_b),
            CountingViewNode(id="n3", position={"x": 520, "y": 120}, label="Node C", view_component=view_c),
        ],
        width=900,
        height=600,
    )
    serve_component(page, flow)

    wait_until(lambda: view_a.render_count > 0 and view_b.render_count > 0 and view_c.render_count > 0, timeout=8000)
    assert view_a._models
    b_count_before = view_b.render_count
    c_count_before = view_c.render_count

    _node_locator(page, "Node A").click(force=True)
    page.keyboard.press("Backspace")
    wait_until(lambda: all(node.id != "n1" for node in flow.nodes), timeout=8000)

    # Let any queued rerenders settle; surviving nodes should not rerender.
    page.wait_for_timeout(300)
    assert not view_a._models
    assert view_b.render_count == b_count_before
    assert view_c.render_count == c_count_before


def test_connectable_handles_data_source_to_sink(page):
    """Test connecting from a data source to a data sink."""
    data_source = NodeType(
        type="data_source",
        label="Data Source",
        outputs=["data"],
        output_connectable_start=True,
        output_connectable_end=False,
    )

    data_sink = NodeType(
        type="data_sink",
        label="Data Sink",
        inputs=["data"],
        input_connectable_start=False,
        input_connectable_end=True,
    )

    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="data_source", position={"x": 100, "y": 150}, data={}).to_dict(),
            NodeSpec(id="sink", type="data_sink", position={"x": 400, "y": 150}, data={}).to_dict(),
        ],
        node_types={
            "data_source": data_source,
            "data_sink": data_sink,
        },
        width=900,
        height=600,
    )
    serve_component(page, flow)
    _wait_for_viewport(page)

    # Connect from source output to sink input
    source_handle = _node_locator(page, "Data Source").locator(".react-flow__handle-right").first
    sink_handle = _node_locator(page, "Data Sink").locator(".react-flow__handle-left").first

    source_handle.drag_to(sink_handle, force=True)

    def _edge_created():
        return len(flow.edges) == 1 and flow.edges[0]["source"] == "source" and flow.edges[0]["target"] == "sink"

    wait_until(_edge_created, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(1)


def test_connectable_handles_transform_node(page):
    """Test that a transform node with default connectable flags allows all connections."""
    transform = NodeType(
        type="transform",
        label="Transform",
        inputs=["in"],
        outputs=["out"],
    )

    flow = ReactFlow(
        nodes=[
            NodeSpec(id="t1", type="transform", position={"x": 100, "y": 150}, data={}).to_dict(),
            NodeSpec(id="t2", type="transform", position={"x": 400, "y": 150}, data={}).to_dict(),
        ],
        node_types={
            "transform": transform,
        },
        width=900,
        height=600,
    )
    serve_component(page, flow)
    _wait_for_viewport(page)

    # Connect from first transform output to second transform input
    source_handle = _node_locator(page, "Transform").first.locator(".react-flow__handle-right").first
    target_handle = _node_locator(page, "Transform").nth(1).locator(".react-flow__handle-left").first

    source_handle.drag_to(target_handle, force=True)

    def _edge_created():
        return len(flow.edges) == 1

    wait_until(_edge_created, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(1)


def test_connectable_handles_monitor_node(page):
    """Test monitor node with restricted input and output connectability."""
    monitor = NodeType(
        type="monitor",
        label="Monitor",
        inputs=["in"],
        outputs=["status"],
        input_connectable_start=False,
        output_connectable_end=False,
        output_connectable_start=True,
    )

    data_source = NodeType(
        type="data_source",
        label="Source",
        outputs=["data"],
    )

    data_sink = NodeType(
        type="data_sink",
        label="Sink",
        inputs=["data"],
    )

    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="data_source", position={"x": 50, "y": 150}, data={}).to_dict(),
            NodeSpec(id="monitor", type="monitor", position={"x": 300, "y": 150}, data={}).to_dict(),
            NodeSpec(id="sink", type="data_sink", position={"x": 550, "y": 150}, data={}).to_dict(),
        ],
        node_types={
            "data_source": data_source,
            "monitor": monitor,
            "data_sink": data_sink,
        },
        width=900,
        height=600,
    )
    serve_component(page, flow)
    _wait_for_viewport(page)

    # Connect source to monitor input (should work)
    source_handle = _node_locator(page, "Source").locator(".react-flow__handle-right").first
    monitor_input = _node_locator(page, "Monitor").locator(".react-flow__handle-left").first

    source_handle.drag_to(monitor_input, force=True)

    def _first_edge_created():
        return len(flow.edges) == 1

    wait_until(_first_edge_created, timeout=8000)

    # Connect monitor output to sink input (should work)
    monitor_output = _node_locator(page, "Monitor").locator(".react-flow__handle-right").first
    sink_handle = _node_locator(page, "Sink").locator(".react-flow__handle-left").first

    monitor_output.drag_to(sink_handle)

    def _second_edge_created():
        return len(flow.edges) == 2

    wait_until(_second_edge_created, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(2)


def test_connectable_handles_multiple_inputs_outputs(page):
    """Test node with multiple inputs and outputs respects connectable flags."""
    multi_node = NodeType(
        type="multi",
        label="Multi",
        inputs=["in1", "in2"],
        outputs=["out1", "out2"],
        input_connectable_start=False,
        output_connectable_end=False,
    )

    basic_node = NodeType(
        type="basic",
        label="Basic",
        inputs=["in"],
        outputs=["out"],
    )

    flow = ReactFlow(
        nodes=[
            NodeSpec(id="basic1", type="basic", position={"x": 50, "y": 100}, data={}).to_dict(),
            NodeSpec(id="multi", type="multi", position={"x": 300, "y": 150}, data={}).to_dict(),
            NodeSpec(id="basic2", type="basic", position={"x": 600, "y": 200}, data={}).to_dict(),
        ],
        node_types={
            "multi": multi_node,
            "basic": basic_node,
        },
        width=900,
        height=600,
    )
    serve_component(page, flow)
    _wait_for_viewport(page)

    # Connect basic1 output to multi input
    basic1_handle = _node_locator(page, "Basic").first.locator(".react-flow__handle-right").first
    multi_input = _node_locator(page, "Multi").locator(".react-flow__handle-left").first

    basic1_handle.drag_to(multi_input, force=True)

    def _first_edge_created():
        return len(flow.edges) == 1

    wait_until(_first_edge_created, timeout=8000)

    # Connect multi output to basic2 input
    multi_output = _node_locator(page, "Multi").locator(".react-flow__handle-right").first
    basic2_handle = _node_locator(page, "Multi").locator(".react-flow__handle-left").first

    multi_output.drag_to(basic2_handle, force=True)

    def _second_edge_created():
        return len(flow.edges) == 2

    wait_until(_second_edge_created, timeout=8000)
    expect(page.locator(".react-flow__edge")).to_have_count(2)


def test_connectable_handles_programmatic_edge_with_restricted_handles(page):
    """Test that programmatically added edges work even with restricted connectable flags."""
    data_source = NodeType(
        type="data_source",
        label="Source",
        outputs=["data"],
        output_connectable_start=True,
        output_connectable_end=False,
    )

    data_sink = NodeType(
        type="data_sink",
        label="Sink",
        inputs=["data"],
        input_connectable_start=False,
        input_connectable_end=True,
    )

    flow = ReactFlow(
        nodes=[
            NodeSpec(id="source", type="data_source", position={"x": 100, "y": 150}, data={}).to_dict(),
            NodeSpec(id="sink", type="data_sink", position={"x": 400, "y": 150}, data={}).to_dict(),
        ],
        edges=[EdgeSpec(id="e1", source="source", target="sink", sourceHandle="data", targetHandle="data").to_dict()],
        node_types={
            "data_source": data_source,
            "data_sink": data_sink,
        },
        width=900,
        height=600,
    )
    serve_component(page, flow)

    # Verify the programmatic edge is rendered
    expect(page.locator(".react-flow__edge")).to_have_count(1)

    # Verify Python state has the edge
    assert len(flow.edges) == 1
    assert flow.edges[0]["source"] == "source"
    assert flow.edges[0]["target"] == "sink"


_NODE_COUNT_PROBE = """
(container) => {
  window.__nodeCounts = [container.childElementCount];
  window.__probeObserver = new MutationObserver(() => {
    window.__nodeCounts.push(container.childElementCount);
  });
  window.__probeObserver.observe(container, {childList: true});
}
"""


def _record_node_counts(page):
    """Start recording every node-container child count the browser renders.

    The probe is installed on the element Playwright resolves rather than
    looked up with ``document.querySelector``, which cannot reach into the
    component's shadow root.
    """
    container = page.locator(".react-flow__nodes")
    expect(container).to_have_count(1)
    container.evaluate(_NODE_COUNT_PROBE)


def _recorded_node_counts(page):
    """Return the recorded counts once the graph has settled."""
    page.wait_for_timeout(300)
    return page.evaluate("window.__nodeCounts")


def _flow_document(flow):
    """Return the Document the served flow is rendered into."""
    ref = next(iter(flow._models))
    return flow._models[ref][0].document


def _plain_flow(count=6):
    return ReactFlow(
        nodes=[NodeSpec(id=f"n{i}", position={"x": 160 * i, "y": 0}, label=f"N{i}").to_dict() for i in range(count)],
        edges=[EdgeSpec(id=f"e{i}", source=f"n{i}", target=f"n{i + 1}").to_dict() for i in range(count - 1)],
        enable_multiselect=True,
        width=1200,
        height=600,
    )


def test_remove_node_batch_does_not_render_intermediate_graphs(page):
    """The browser must never see a partially-removed graph.

    Removing nodes one at a time syncs each intermediate graph, which renders
    as the nodes disappearing progressively instead of all at once.
    """
    flow = _plain_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__node")).to_have_count(6)

    _record_node_counts(page)
    flow.remove_node(["n1", "n2", "n3", "n4"])

    expect(page.locator(".react-flow__node")).to_have_count(2)
    counts = _recorded_node_counts(page)
    assert set(counts) <= {6, 2}, f"intermediate graphs were rendered: {counts}"


def test_hold_does_not_render_intermediate_graphs(page):
    """``pn.io.hold`` batches a loop of single removals into one render."""
    flow = _plain_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__node")).to_have_count(6)

    _record_node_counts(page)
    # In a served app callbacks already run with a current Document, so
    # ``pn.io.hold()`` needs no argument; the test drives the flow from
    # another thread and has to name the Document explicitly.
    with pn.io.hold(_flow_document(flow)):
        for node_id in ["n1", "n2", "n3", "n4"]:
            flow.remove_node(node_id)

    expect(page.locator(".react-flow__node")).to_have_count(2)
    counts = _recorded_node_counts(page)
    assert set(counts) <= {6, 2}, f"intermediate graphs were rendered: {counts}"


def test_multi_select_delete_does_not_render_intermediate_graphs(page):
    """Deleting a multi-node selection from the browser renders once."""
    flow = _plain_flow()
    serve_component(page, flow)
    expect(page.locator(".react-flow__node")).to_have_count(6)

    _node_locator(page, "N1").click(force=True)
    for label in ("N2", "N3", "N4"):
        _node_locator(page, label).click(force=True, modifiers=["Shift"])
    wait_until(lambda: len(flow.selection["nodes"]) == 4, timeout=8000)

    _record_node_counts(page)
    page.keyboard.press("Backspace")

    wait_until(lambda: len(flow.nodes) == 2, timeout=8000)
    expect(page.locator(".react-flow__node")).to_have_count(2)
    counts = _recorded_node_counts(page)
    assert set(counts) <= {6, 2}, f"intermediate graphs were rendered: {counts}"


def _drop(locator, data_by_type, offset=None, files=()):
    """Dispatch dragover and drop on *locator*, returning whether the drop was accepted.

    *files* are ``(name, mime_type, content)`` tuples added as OS files.
    """
    box = locator.bounding_box()
    x, y = offset or (box["width"] / 2, box["height"] / 2)
    return locator.evaluate(
        """(el, [data, files, x, y]) => {
          const rect = el.getBoundingClientRect()
          const init = (dt) => ({
            dataTransfer: dt, bubbles: true, cancelable: true, composed: true,
            clientX: rect.left + x, clientY: rect.top + y,
          })
          const dt = new DataTransfer()
          for (const [type, value] of Object.entries(data)) dt.setData(type, value)
          for (const [name, type, content] of files) dt.items.add(new File([content], name, { type }))
          const over = new DragEvent("dragover", init(dt))
          el.dispatchEvent(over)
          el.dispatchEvent(new DragEvent("drop", init(dt)))
          return over.defaultPrevented
        }""",
        [data_by_type, [list(f) for f in files], x, y],
    )


def _drop_flow(**params):
    params.setdefault("drop_types", ["application/x-test"])
    flow = ReactFlow(
        nodes=[NodeSpec(id="n1", type="step", label="Step", position={"x": 0, "y": 0}).to_dict()],
        node_types={"step": NodeType(type="step", inputs=["in"], outputs=["out"])},
        width=600,
        height=400,
        **params,
    )
    drops = []
    flow.on("drop", drops.append)
    return flow, drops


def test_drop_on_pane_emits_payload_and_flow_position(page):
    flow, drops = _drop_flow()
    serve_component(page, flow)
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    assert _drop(pane, {"application/x-test": '{"path": [0, 2]}'}, offset=(20, 30))
    wait_until(lambda: len(drops) == 1, timeout=8000)
    drop = drops[0]
    assert drop["drop_type"] == "application/x-test"
    assert drop["data"] == {"path": [0, 2]}
    assert drop["target"] is None

    viewport = flow.viewport or {"x": 0, "y": 0, "zoom": 1}
    zoom = viewport.get("zoom", 1)
    expected_x = (20 - viewport.get("x", 0)) / zoom
    expected_y = (30 - viewport.get("y", 0)) / zoom
    assert drop["position"]["x"] == pytest.approx(expected_x, abs=2)
    assert drop["position"]["y"] == pytest.approx(expected_y, abs=2)


def test_drop_of_unaccepted_type_is_ignored(page):
    flow, drops = _drop_flow()
    serve_component(page, flow)
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    assert not _drop(pane, {"text/plain": "hello"})
    page.wait_for_timeout(300)
    assert drops == []


def test_drop_on_handle_reports_target(page):
    flow, drops = _drop_flow()
    serve_component(page, flow)
    handle = page.locator(".react-flow__handle-left")
    expect(handle).to_be_visible()

    assert _drop(handle, {"application/x-test": "plain"})
    wait_until(lambda: len(drops) == 1, timeout=8000)
    assert drops[0]["data"] == "plain"
    assert drops[0]["target"] == {"node_id": "n1", "handle_id": "in", "direction": "input"}


def test_drop_on_node_reports_node_target(page):
    flow, drops = _drop_flow()
    serve_component(page, flow)
    node = page.locator(".react-flow__node")
    expect(node).to_be_visible()

    assert _drop(node, {"application/x-test": "{}"})
    wait_until(lambda: len(drops) == 1, timeout=8000)
    assert drops[0]["target"] == {"node_id": "n1", "handle_id": None, "direction": None}


def test_drop_of_files_sends_their_contents(page):
    flow, drops = _drop_flow(drop_types=["Files"])
    serve_component(page, flow)
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    files = [("graph.json", "application/json", '{"nodes": []}'), ("notes.txt", "text/plain", "hi")]
    assert _drop(pane, {}, files=files)
    wait_until(lambda: len(drops) == 1, timeout=8000)
    assert drops[0]["drop_type"] == "Files"
    assert drops[0]["data"] == [
        {"name": "graph.json", "type": "application/json", "size": 13, "content": '{"nodes": []}'},
        {"name": "notes.txt", "type": "text/plain", "size": 2, "content": "hi"},
    ]
    assert drops[0]["target"] is None


def test_file_drop_ignored_unless_files_accepted(page):
    flow, drops = _drop_flow()
    serve_component(page, flow)
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    assert not _drop(pane, {}, files=[("graph.json", "application/json", "{}")])
    page.wait_for_timeout(300)
    assert drops == []


def test_drop_ignored_when_not_editable(page):
    flow, drops = _drop_flow(editable=False)
    serve_component(page, flow)
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    assert not _drop(pane, {"application/x-test": "{}"})
    page.wait_for_timeout(300)
    assert drops == []


def test_drop_from_menu_demo(page):
    pmui = pytest.importorskip("panel_material_ui")
    if "draggable" not in pmui.MenuList.param:
        pytest.skip("panel-material-ui MenuList does not support draggable items")
    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "examples" / "drop_from_menu.py"))
    flow = namespace["flow"]
    serve_component(page, namespace["demo"])

    items = page.locator(".MuiListItemButton-root")
    pane = page.locator(".react-flow__pane")
    expect(pane).to_be_visible()

    items.filter(has_text="CSV file").drag_to(pane, target_position={"x": 80, "y": 80})
    wait_until(lambda: [n["label"] for n in flow.nodes] == ["Sink", "CSV file"], timeout=8000)

    items.filter(has_text="Database").drag_to(page.locator(".react-flow__node[data-id='sink'] .react-flow__handle-left"))
    wait_until(lambda: len(flow.edges) == 1, timeout=8000)
    database = next(n for n in flow.nodes if n["label"] == "Database")
    assert flow.edges[0]["source"] == database["id"]
    assert flow.edges[0]["target"] == "sink"
    assert database["position"]["x"] < 400

    items.filter(has_text="Sources").first.drag_to(pane, target_position={"x": 200, "y": 300})
    page.wait_for_timeout(500)
    assert len(flow.nodes) == 3


# Canvases inside an element, including its descendants' shadow roots, where Bokeh renders.
_DEEP_CANVASES = """el => {
  const count = (node) => {
    let n = node.tagName === "CANVAS" ? 1 : 0
    if (node.shadowRoot) n += count(node.shadowRoot)
    for (const child of node.children || []) n += count(child)
    return n
  }
  return count(el)
}"""


_DEEP_STYLE_TEXT = """el => {
  const texts = []
  const walk = (node) => {
    if (node.tagName === "STYLE") texts.push(node.textContent)
    if (node.shadowRoot) walk(node.shadowRoot)
    for (const child of node.children || []) walk(child)
  }
  walk(el)
  return texts.join("\\n")
}"""


def test_figure_in_node_view_gets_zoom_stylesheet(page):
    from bokeh.plotting import figure

    fig = figure(width=200, height=120)
    fig.line([0, 1, 2], [0, 1, 0])
    flow = ReactFlow(
        nodes=[
            {"id": "n1", "label": "Plot", "position": {"x": 0, "y": 0}, "data": {}, "view": pn.Column(pn.pane.Bokeh(fig))},
            {"id": "n2", "label": "Text", "position": {"x": 300, "y": 0}, "data": {}, "view": pn.pane.Markdown("TEXT-VIEW")},
        ],
        width=700,
        height=400,
    )
    serve_component(page, flow)

    plot = page.locator(".react-flow__node[data-id='n1'] .rf-node-view-wrapper")
    wait_until(lambda: "--rf-inverse-zoom" in plot.evaluate(_DEEP_STYLE_TEXT), page, timeout=8000)
    text = page.locator(".react-flow__node[data-id='n2'] .rf-node-view-wrapper")
    expect(text).to_contain_text("TEXT-VIEW")
    assert "--rf-inverse-zoom" not in text.evaluate(_DEEP_STYLE_TEXT)


def test_opening_side_editor_does_not_lay_out_node_views(page):
    class CardNode(Node):
        def __panel__(self):
            return pn.Column(pn.pane.Markdown(f"Card {self.id}"), pn.widgets.Button(label="Go"))

        def editor(self, data, schema, *, id, type, on_patch):
            return pn.Column(*(pn.widgets.TextInput(placeholder=f"Field {i}") for i in range(5)))

    flow = ReactFlow(
        nodes=[CardNode(id=f"n{i}", label=f"Node {i}", position={"x": 220 * (i % 4), "y": 160 * (i // 4)}) for i in range(8)],
        editor_mode="side",
        width=1000,
        height=600,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__node .bk-panel-models-markup-HTML")).to_have_count(8)
    page.wait_for_timeout(500)

    ref = next(iter(flow._models))
    view_ids = [model.id for model in flow._models[ref][0].data._views]
    page.evaluate(
        """(ids) => {
          window.__nodeLayouts = 0
          for (const id of ids) {
            for (const view of Bokeh.index.find_by_id(id)) {
              const update = view.update_bbox
              view.update_bbox = function () { window.__nodeLayouts++; return update.call(this) }
            }
          }
        }""",
        view_ids,
    )

    _node_locator(page, "Node 0").locator(".rf-node-label").click()
    expect(page.locator("input").nth(4)).to_be_visible()
    page.wait_for_timeout(500)
    assert page.evaluate("window.__nodeLayouts") == 0


def test_adding_node_type_keeps_other_nodes_mounted(page):
    from bokeh.plotting import figure

    fig = figure(width=200, height=120)
    fig.line([0, 1, 2], [0, 1, 0])
    flow = ReactFlow(
        nodes=[
            {
                "id": "n1",
                "type": "step",
                "label": "Step",
                "position": {"x": 0, "y": 0},
                "data": {},
                "view": pn.pane.Bokeh(fig),
            }
        ],
        node_types={"step": NodeType(type="step", inputs=["in"], outputs=["out"])},
        width=700,
        height=400,
    )

    # Mutate from a server callback, the way lazily loaded component types arrive.
    def add_type(_):
        flow.node_types = {**flow.node_types, "other": NodeType(type="other", inputs=["in"])}
        flow.add_node(
            {
                "id": "n2",
                "type": "other",
                "label": "Other",
                "position": {"x": 350, "y": 0},
                "data": {},
                "view": pn.pane.Markdown("OTHER-VIEW"),
            }
        )

    button = pn.widgets.Button(label="Add type")
    button.on_click(add_type)
    serve_component(page, pn.Column(button, flow))

    wrapper = page.locator(".react-flow__node[data-id='n1'] .rf-node-view-wrapper")
    wait_until(lambda: wrapper.evaluate(_DEEP_CANVASES) > 0, timeout=8000)
    wrapper.evaluate("el => { el.__marker = true }")

    page.get_by_role("button", name="Add type").click()
    expect(page.locator(".react-flow__node[data-id='n2']", has_text="OTHER-VIEW")).to_have_count(1)

    # The same element proves the node was not remounted, so its view was never detached.
    assert wrapper.evaluate("el => el.__marker === true")
    assert wrapper.evaluate(_DEEP_CANVASES) > 0


def _inside(inner, outer):
    return (
        inner["x"] >= outer["x"]
        and inner["y"] >= outer["y"]
        and inner["x"] + inner["width"] <= outer["x"] + outer["width"]
        and inner["y"] + inner["height"] <= outer["y"] + outer["height"]
    )


def test_fit_view_fits_replaced_nodes(page):
    flow = _plain_flow(count=2)
    serve_component(page, flow)
    expect(_node_locator(page, "N0")).to_have_count(1)
    initial = flow.viewport

    # The held nodes change reaches the browser after the fit request, which
    # must still wait for the new graph instead of fitting the old one.
    with pn.io.hold(_flow_document(flow)):
        flow.nodes = [
            NodeSpec(id="far1", position={"x": 5000, "y": 4000}, label="Far 1").to_dict(),
            NodeSpec(id="far2", position={"x": 5600, "y": 4300}, label="Far 2").to_dict(),
        ]
        flow.fit_view()

    pane = _pane_locator(page)
    for label in ("Far 1", "Far 2"):
        expect(_node_locator(page, label)).to_have_count(1)
        wait_until(lambda label=label: _inside(_node_locator(page, label).bounding_box(), pane.bounding_box()), page=page, timeout=8000)
    wait_until(lambda: flow.viewport is not None and flow.viewport != initial and flow.viewport["x"] < -1000, page=page, timeout=8000)


def test_fit_view_to_node_subset(page):
    flow = _plain_flow(count=6)
    flow.viewport = {"x": 0, "y": 0, "zoom": 1}
    serve_component(page, flow)
    expect(page.locator(".react-flow__node")).to_have_count(6)

    flow.fit_view("n5", max_zoom=2, duration=200)

    def _zoomed_to_last_node():
        viewport = flow.viewport or {}
        return viewport.get("zoom") == 2 and viewport.get("x", 0) < -1000

    wait_until(_zoomed_to_last_node, page=page, timeout=8000)
    pane_box = _pane_locator(page).bounding_box()
    assert _inside(_node_locator(page, "N5").bounding_box(), pane_box)
    assert not _inside(_node_locator(page, "N0").bounding_box(), pane_box)


def test_fit_view_waits_for_requested_node_revision(page):
    flow = _plain_flow(count=2)
    serve_component(page, flow)
    expect(_node_locator(page, "N0")).to_have_count(1)
    wait_until(lambda: flow.viewport is not None, page=page, timeout=8000)
    page.wait_for_timeout(300)
    before = flow.viewport

    # Simulates a fit request overtaking the nodes change it depends on.
    flow._send_msg({"type": "fit_view", "node_revision": flow._node_update_count + 1, "options": {"padding": 0.5}})
    page.wait_for_timeout(500)
    assert flow.viewport == before

    flow.nodes = [NodeSpec(id="far", position={"x": 5000, "y": 4000}, label="Far").to_dict()]

    wait_until(lambda: flow.viewport["x"] < -1000, page=page, timeout=8000)
    assert _inside(_node_locator(page, "Far").bounding_box(), _pane_locator(page).bounding_box())


@pytest.mark.parametrize("editable", [True, False])
def test_node_click_emits_event(page, editable):
    flow = _make_flow()
    flow.editable = editable
    events = []
    flow.on("node_clicked", events.append)
    serve_component(page, flow)

    _node_locator(page, "End").locator(".rf-node-label").click()

    wait_until(lambda: len(events) == 1, timeout=8000)
    assert events[0]["node_id"] == "n2"
    assert set(events[0]["position"]) == {"x", "y"}


def test_node_drag_does_not_emit_click(page):
    flow = _make_flow()
    clicks, moves = [], []
    flow.on("node_clicked", clicks.append)
    flow.on("node_moved", moves.append)
    serve_component(page, flow)

    box = _node_locator(page, "End").locator(".rf-node-label").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 60, box["y"] + box["height"] / 2 + 40, steps=5)
    page.mouse.up()

    wait_until(lambda: len(moves) > 0, timeout=8000)
    time.sleep(0.5)
    assert clicks == []


def test_click_inside_node_view_does_not_emit_node_click(page):
    button = pn.widgets.Button(label="Inside")
    pressed = []
    button.on_click(pressed.append)
    flow = ReactFlow(
        nodes=[{"id": "n1", "position": {"x": 0, "y": 0}, "label": "Holder", "data": {}, "view": button}],
        width=900,
        height=600,
    )
    clicks = []
    flow.on("node_clicked", clicks.append)
    serve_component(page, flow)

    page.locator(".react-flow__node[data-id='n1'] .rf-node-view-wrapper").get_by_role("button", name="Inside").click()
    wait_until(lambda: len(pressed) == 1, timeout=8000)

    _node_locator(page, "Holder").locator(".rf-node-label").click()
    wait_until(lambda: len(clicks) >= 1, timeout=8000)
    time.sleep(0.5)
    assert len(clicks) == 1


def test_click_inside_toolbar_editor_does_not_emit_node_click(page):
    flow = _make_flow(editor_mode="toolbar")
    clicks = []
    flow.on("node_clicked", clicks.append)
    serve_component(page, flow)

    _node_locator(page, "Start").get_by_label("Show node toolbar").click()
    editor = page.locator(".react-flow__node-toolbar .jsoneditor").first
    expect(editor).to_be_visible()
    editor.click()

    _node_locator(page, "End").locator(".rf-node-label").click()
    wait_until(lambda: len(clicks) == 1, timeout=8000)
    assert clicks[0]["node_id"] == "n2"


def test_read_only_drag_across_node_does_not_emit_click(page):
    flow = _make_flow()
    flow.editable = False
    clicks = []
    flow.on("node_clicked", clicks.append)
    serve_component(page, flow)

    node = _node_locator(page, "End")
    start = node.bounding_box()
    box = node.locator(".rf-node-label").bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 80, box["y"] + box["height"] / 2 + 50, steps=5)
    page.mouse.up()

    # NodeSpec nodes are sent with draggable=True, which overrides editable=False;
    # whether the node drags or the canvas pans, the node moves on screen.
    wait_until(lambda: abs(node.bounding_box()["x"] - start["x"]) > 20, timeout=8000)
    time.sleep(0.5)
    assert clicks == []


def test_read_only_node_view_widgets_are_interactive(page):
    button = pn.widgets.Button(label="Inside")
    pressed = []
    button.on_click(pressed.append)
    flow = ReactFlow(
        nodes=[{"id": "n1", "position": {"x": 0, "y": 0}, "label": "Holder", "data": {}, "view": button}],
        editable=False,
        width=900,
        height=600,
    )
    serve_component(page, flow)

    page.locator(".react-flow__node[data-id='n1'] .rf-node-view-wrapper").get_by_role("button", name="Inside").click()
    wait_until(lambda: len(pressed) == 1, timeout=8000)


def test_click_inside_inline_editor_does_not_emit_node_click(page):
    flow = _make_flow(editor_mode="node")
    clicks = []
    flow.on("node_clicked", clicks.append)
    serve_component(page, flow)

    editor = _node_locator(page, "Start").locator(".rf-node-inline-editor .jsoneditor").first
    expect(editor).to_be_visible()
    editor.click()

    _node_locator(page, "End").locator(".rf-node-label").click()
    wait_until(lambda: len(clicks) >= 1, timeout=8000)
    time.sleep(0.5)
    assert [event["node_id"] for event in clicks] == ["n2"]


def test_mounting_views_without_figures_does_not_poll_ready_state(page):
    pmui = pytest.importorskip("panel_material_ui")
    page.add_init_script(
        """
        window.__readyPolls = 0
        const setTimeout_ = window.setTimeout
        window.setTimeout = function (fn, delay, ...args) {
          if (delay === 25) {
            window.__readyPolls++
          }
          return setTimeout_.call(this, fn, delay, ...args)
        }
        """
    )
    flow = ReactFlow(
        nodes=[
            {
                "id": f"n{i}",
                "position": {"x": 220 * (i % 10), "y": 120 * (i // 10)},
                "data": {},
                "view": pn.Column(pn.pane.Markdown(f"Card {i}"), pmui.Button(label="Go")),
            }
            for i in range(60)
        ],
        width=1000,
        height=600,
    )
    serve_component(page, flow)
    expect(page.locator(".react-flow__node .bk-panel-models-markup-HTML")).to_have_count(60)
    page.wait_for_timeout(500)

    assert page.evaluate("window.__readyPolls") == 0
