"""The event-tracker template (jimemo#5ys8): open tasks by owner, a dated
rail from today to the event with due dates on it, and a dependency graph
of blocked tasks, all static. The template does its own date arithmetic
and graph layout in Jinja, so these pin the numbers it computes."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jimemo._paths import REPO_ROOT
from jimemo.cli import main
from jimemo.content import load_content
from jimemo.manifest import load_manifest
from jimemo.render import render_page

TEMPLATE = REPO_ROOT / "templates" / "event-tracker"
SAMPLE = TEMPLATE / "sample" / "content.yaml"


def render_text(tmp_path, text, name="content.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    content = load_content(path, load_manifest(TEMPLATE))
    return render_page(TEMPLATE, content, base_dir=tmp_path)


def render_sample():
    content = load_content(SAMPLE, load_manifest(TEMPLATE))
    return render_page(TEMPLATE, content, base_dir=SAMPLE.parent)


MINIMAL = """\
title: Harbour lantern walk
today: 2027-03-01
event_date: 2027-03-11
people:
  - {id: ana, name: Ana Example, role: Lead}
  - {id: bo, name: Bo Example}
tasks:
  - {id: t1, title: Book the hall, owner: ana, due: 2027-03-06}
  - {id: t2, title: Print the map, owner: bo, due: 2027-02-25, depends_on: [t1]}
  - {id: t3, title: Pack the lanterns, owner: bo, depends_on: [t2, t1]}
  - {id: t4, title: Thank the volunteers, owner: ana, due: 2027-03-20}
  - {id: t5, title: "Is the pier open?", owner: ana, kind: question}
milestones:
  - {date: 2027-03-03, title: Posters up}
"""


def lane_marks(html):
    """[(lane classes, --at value)] for every lane on the rail, in order."""
    return re.findall(
        r'<li class="(jm-rail__lane[^"]*)".*?class="jm-rail__mark" style="--at: ([0-9.]+)%"',
        html, flags=re.S)


def test_sample_renders_and_passes_check(tmp_path):
    out = tmp_path / "tracker.html"
    assert main(["render", "event-tracker", str(SAMPLE), "-o", str(out)]) == 0
    assert main(["check", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "<script" not in html


def test_sample_renders_in_both_color_modes(tmp_path):
    for theme in ("light", "dark"):
        out = tmp_path / f"{theme}.html"
        assert main(["render", "event-tracker", str(SAMPLE), "-o", str(out),
                     "--theme", theme]) == 0
        assert main(["check", str(out)]) == 0


def test_rail_places_dates_between_today_and_the_event(tmp_path):
    html = render_text(tmp_path, MINIMAL)
    marks = lane_marks(html)
    # Sorted by date: t2 (overdue), the milestone, t1, the event, t4 (after).
    assert [m[1] for m in marks] == ["0.0", "20.0", "50.0", "100.0", "100.0"]
    assert "jm-rail__lane--overdue" in marks[0][0]
    assert "jm-rail__lane--milestone" in marks[1][0]
    assert "jm-rail__lane--event" in marks[3][0]
    assert "jm-rail__lane--after" in marks[4][0]
    # Undated tasks are not on the rail.
    rail = html.split('class="jm-rail"', 1)[1].split("</section>", 1)[0]
    assert "Pack the lanterns" not in rail
    assert "10 days" in html


def test_rail_accepts_json_string_dates(tmp_path):
    json_text = """{"title": "Walk", "today": "2027-03-01", "event_date": "2027-03-11",
      "people": [{"id": "ana", "name": "Ana Example"}],
      "tasks": [{"id": "t1", "title": "Book the hall", "owner": "ana", "due": "2027-03-06"}]}"""
    marks = lane_marks(render_text(tmp_path, json_text, name="content.json"))
    assert [m[1] for m in marks] == ["50.0", "100.0"]


def test_rail_day_arithmetic_crosses_month_and_leap_day(tmp_path):
    text = MINIMAL.replace("2027-03-01", "2028-02-27").replace(
        "event_date: 2027-03-11", "event_date: 2028-03-08").replace(
        "due: 2027-03-06", "due: 2028-03-03")
    marks = lane_marks(render_text(tmp_path, text))
    # 2028 is a leap year: Feb 27 -> Mar 3 is 5 days of 10.
    assert ("jm-rail__lane jm-rail__lane--task", "50.0") in marks


def test_dependency_graph_columns_follow_dependency_depth(tmp_path):
    html = render_text(tmp_path, MINIMAL)
    graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
    nodes = re.findall(r'<g class="jm-depgraph__node[^"]*" transform="translate\((\d+) (\d+)\)">'
                       r'\s*<title>([^<]*)</title>', graph)
    xs = {title.split(" ")[0]: int(x) for x, _, title in nodes}
    # t1 blocks t2 blocks t3: three columns. t4 and t5 take no part.
    assert set(xs) == {"t1", "t2", "t3"}
    assert xs["t1"] < xs["t2"] < xs["t3"]
    # Three edges: t1->t2, t2->t3, t1->t3.
    assert graph.count('class="jm-depgraph__edge"') == 3
    assert "Pack the lanterns" in graph
    # A text list says the same for readers without the picture.
    assert "waits on t2, t1" in graph or "waits on t2 Print the map" in graph


def test_dependency_graph_survives_a_cycle_and_unknown_ids(tmp_path):
    text = MINIMAL.replace("depends_on: [t1]}", "depends_on: [t1, t3, gone]}").replace(
        "  - {id: t1, title: Book the hall, owner: ana, due: 2027-03-06}",
        "  - {id: t1, title: Book the hall, owner: ana, due: 2027-03-06, depends_on: [t3]}")
    html = render_text(tmp_path, text)
    assert 'class="jm-depgraph__svg"' in html
    assert "gone" not in html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]


def test_nothing_blocked_says_so(tmp_path):
    text = re.sub(r", depends_on: \[[^\]]*\]", "", MINIMAL)
    html = render_text(tmp_path, text)
    assert "<svg" not in html
    assert "Nothing is blocked" in html


def test_tasks_grouped_by_owner_in_people_order_sorted_by_due(tmp_path):
    html = render_text(tmp_path, MINIMAL)
    owners = html.split('class="jm-owners"', 1)[1].split("</section>", 1)[0]
    assert owners.index("Ana Example") < owners.index("Bo Example")
    ana = owners.split("Ana Example", 1)[1].split("Bo Example", 1)[0]
    # Due dates first, ascending; undated last.
    assert ana.index("Book the hall") < ana.index("Thank the volunteers") < ana.index("pier")
    assert "Q: Is the pier open?" in ana
    bo = owners.split("Bo Example", 1)[1]
    assert "jm-owner__task--overdue" in bo
    assert "waits on" in bo


def test_bad_date_is_left_off_the_rail(tmp_path):
    text = MINIMAL.replace("due: 2027-03-06", "due: next week")
    marks = lane_marks(render_text(tmp_path, text))
    assert len(marks) == 4


def test_a_single_dependency_may_be_written_without_a_list(tmp_path):
    text = MINIMAL.replace("depends_on: [t1]}", "depends_on: t1}")
    html = render_text(tmp_path, text)
    graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
    assert graph.count('class="jm-depgraph__edge"') == 3


def test_a_single_numeric_dependency_may_be_written_without_a_list(tmp_path):
    # YAML reads a bare 1 or 0 as a number, not a string; both name a task.
    for first in ("1", "0"):
        text = (MINIMAL.replace("id: t1,", "id: %s," % first)
                .replace("depends_on: [t1]}", "depends_on: %s}" % first)
                .replace("depends_on: [t2, t1]}", "depends_on: [t2, %s]}" % first))
        html = render_text(tmp_path, text)
        graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
        assert graph.count('class="jm-depgraph__edge"') == 3, first


def test_dependency_graph_is_never_scaled_down_on_screen():
    # A long chain is wider than any column. Scaling it to fit shrinks the
    # labels below a readable size, so on screen the frame scrolls instead.
    css = (REPO_ROOT / "toolkit" / "components" / "dep-graph.css").read_text(encoding="utf-8")
    screen, _, printed = css.partition("@media print")
    assert re.search(r"\.jm-depgraph__svg\s*\{[^}]*max-width:\s*none", screen)
    assert "max-width: 100%" not in screen
    assert re.search(r"\.jm-depgraph__frame\s*\{[^}]*overflow-x:\s*auto", screen)
    assert re.search(r"\.jm-depgraph__svg\s*\{[^}]*max-width:\s*100%", printed)


def test_a_task_with_no_owner_is_listed_as_unassigned(tmp_path):
    # Owner and due are optional; a task with neither and no dependency
    # appears on neither the rail nor the graph, so the owner list must
    # carry it or its title never reaches the page.
    text = MINIMAL.replace(
        "milestones:", "  - {id: t6, title: Find a ferry timetable}\nmilestones:")
    html = render_text(tmp_path, text)
    owners = html.split('class="jm-owners"', 1)[1].split("</section>", 1)[0]
    assert "Unassigned" in owners
    assert owners.index("Bo Example") < owners.index("Unassigned")
    assert "Find a ferry timetable" in owners.split("Unassigned", 1)[1]


def test_no_unassigned_group_when_every_task_has_an_owner(tmp_path):
    html = render_text(tmp_path, MINIMAL)
    assert "Unassigned" not in html


def test_task_ids_differing_only_in_case_stay_distinct(tmp_path):
    text = """\
title: Walk
today: 2027-03-01
event_date: 2027-03-11
people: [{id: ana, name: Ana Example}]
tasks:
  - {id: A, title: Upper task, owner: ana, depends_on: [a, B]}
  - {id: a, title: Lower task, owner: ana}
  - {id: B, title: Second upper, owner: ana, depends_on: [b]}
  - {id: b, title: Second lower, owner: ana}
"""
    html = render_text(tmp_path, text)
    graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
    # Four nodes and three edges: A<-a, A<-B, B<-b.
    assert graph.count('<g class="jm-depgraph__node') == 4
    assert graph.count('class="jm-depgraph__edge"') == 3
    assert "Upper task</strong> (Ana Example) waits on a Lower task" in graph


def test_task_text_with_a_less_than_sign_renders_and_passes_check(tmp_path):
    text = MINIMAL.replace("title: Pack the lanterns", 'title: "Confirm cost < 100"')
    src = tmp_path / "content.yaml"
    src.write_text(text, encoding="utf-8")
    out = tmp_path / "out.html"
    assert main(["render", "event-tracker", str(src), "-o", str(out)]) == 0
    assert main(["check", str(out)]) == 0
    assert "Confirm cost &lt; 100" in out.read_text(encoding="utf-8")


def _boxes_and_edges(graph):
    boxes = [(int(x), int(y)) for x, y in re.findall(
        r'<g class="jm-depgraph__node[^"]*" transform="translate\((\d+) (\d+)\)">', graph)]
    w, h = (int(v) for v in re.search(
        r'class="jm-depgraph__box" width="(\d+)" height="(\d+)"', graph).groups())
    edges = re.findall(r'class="jm-depgraph__edge" d="([^"]*)"', graph)
    return boxes, w, h, edges


def _hits_box(p, q, box, w, h):
    """Whether segment p-q (sampled) enters the box's interior."""
    (x0, y0) = box
    for i in range(1, 50):
        x = p[0] + (q[0] - p[0]) * i / 50
        y = p[1] + (q[1] - p[1]) * i / 50
        if x0 < x < x0 + w and y0 < y < y0 + h:
            return True
    return False


def test_edges_that_skip_a_column_route_around_boxes(tmp_path):
    # MINIMAL: t1 -> t3 skips t2's column, all three on the first row, so
    # a straight route would pass under t2's box.
    html = render_text(tmp_path, MINIMAL)
    graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
    boxes, w, h, edges = _boxes_and_edges(graph)
    assert len(edges) == 3
    for d in edges:
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
        points = list(zip(nums[0::2], nums[1::2]))
        for p, q in zip(points, points[1:]):
            for box in boxes:
                assert not _hits_box(p, q, box, w, h), (d, box)


def test_back_edges_of_a_cycle_route_around_boxes(tmp_path):
    text = MINIMAL.replace(
        "  - {id: t1, title: Book the hall, owner: ana, due: 2027-03-06}",
        "  - {id: t1, title: Book the hall, owner: ana, due: 2027-03-06, depends_on: [t3]}")
    html = render_text(tmp_path, text)
    graph = html.split('class="jm-depgraph"', 1)[1].split("</section>", 1)[0]
    boxes, w, h, edges = _boxes_and_edges(graph)
    vb = [int(v) for v in re.search(r'viewBox="0 0 (\d+) (\d+)"', graph).groups()]
    for d in edges:
        nums = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
        points = list(zip(nums[0::2], nums[1::2]))
        for x, y in points:
            assert 0 <= x <= vb[0] and 0 <= y <= vb[1], (d, vb)
        for p, q in zip(points, points[1:]):
            for box in boxes:
                assert not _hits_box(p, q, box, w, h), (d, box)
