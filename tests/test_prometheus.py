import pytest

from canary_verdict.config import Metric, Prometheus
from canary_verdict.prometheus import PrometheusError, growth, read_steps
from canary_verdict.sequential import Policy, Step

ERRORS = Metric(
    "errors", total='all{v="$version"}', bad='bad{v="$version"}', good=None, step_seconds=15, policy=Policy()
)
SLOW = Metric("slow", total='all{v="$version"}', bad=None, good='fast{v="$version"}', step_seconds=15, policy=Policy())


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        pytest.param([(0, 100), (1, 104), (2, 104), (3, 110)], [4, 0, 6], id="a pod that was there before"),
        pytest.param([(2, 7), (3, 9)], [0, 7, 2], id="a pod that starts later counts from zero"),
        pytest.param([(0, 100), (1, 104), (2, 3), (3, 5)], [4, 3, 2], id="a restart"),
        pytest.param([(0, 100), (3, 130)], [0, 0, 30], id="missed scrapes land in the next one"),
        pytest.param([(0, 100), (1, 101)], [1, 0, 0], id="a pod that is gone"),
    ],
)
def test_growth_of_one_counter(samples, expected):
    assert growth([samples], 3) == expected


def test_growth_adds_up_the_pods():
    assert growth([[(0, 1), (1, 3)], [(1, 10), (2, 11)]], 2) == [12, 1]


def read(prometheus, metric=ERRORS, since=1000, now=1049):
    return read_steps(Prometheus(prometheus.url, 2), metric, "new", "old", since, now)


def test_reads_both_versions_step_by_step(prometheus):
    prometheus.counters = {
        'all{v="new"}': [[None, 40, 90], [None, None, 30]],
        'bad{v="new"}': [[None, None, 2]],
        'all{v="old"}': [[5000, 5100, 5230]],
        'bad{v="old"}': [[70, 71, 71]],
    }
    start, steps = read(prometheus)
    assert (start, steps) == (990, [Step(40, 0, 100, 1), Step(80, 2, 130, 0)])


def test_leaves_out_the_step_whose_scrapes_may_still_be_on_their_way(prometheus):
    read(prometheus, since=1000, now=1064)
    assert prometheus.ranges[0] == (990, 1035, 15)
    read(prometheus, since=1000, now=1065)
    assert prometheus.ranges[-1] == (990, 1050, 15)
    assert read(prometheus, since=1000, now=1019) == (990, [])


def test_counts_what_is_not_good_as_bad(prometheus):
    prometheus.counters = {
        'all{v="new"}': [[None, 10, 30]],
        'fast{v="new"}': [[None, 0, 0]],
        'all{v="old"}': [[100, 150, 200]],
        'fast{v="old"}': [[90, 139, 189]],
    }
    assert read(prometheus, SLOW)[1] == [Step(10, 10, 50, 1), Step(20, 20, 50, 0)]


def test_a_good_selector_that_matches_nothing_is_not_a_regression(prometheus):
    prometheus.counters = {'all{v="new"}': [[None, 10, 30]]}
    with pytest.raises(PrometheusError, match=r"slow\.good matches nothing for new"):
        read(prometheus, SLOW)


def test_refuses_more_failures_than_requests(prometheus):
    prometheus.counters = {'all{v="new"}': [[None, 10, 30]], 'bad{v="new"}': [[None, 20, 60]]}
    with pytest.raises(PrometheusError, match="new has more bad requests than requests"):
        read(prometheus)


def test_refuses_a_range_that_prometheus_would_refuse(prometheus):
    with pytest.raises(ValueError, match=r"raise metrics\.errors\.step_seconds"):
        read(prometheus, since=0, now=11_003 * 15)


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ((400, '{"status":"error","error":"parse error"}'), "answered 400 .*parse error"),
        ((200, "<html>login</html>"), "did not return counters"),
        ((200, '{"data":{"result":[{"metric":{},"values":[[990,"NaN"]]}]}}'), "not a finite number"),
        ((200, '{"data":{"result":[{"metric":{},"histograms":[]}]}}'), "did not return counters"),
    ],
)
def test_says_what_prometheus_did_wrong(prometheus, reply, message):
    prometheus.reply = reply
    with pytest.raises(PrometheusError, match=message):
        read(prometheus)


def test_says_that_prometheus_is_unreachable():
    with pytest.raises(PrometheusError, match=r"cannot reach Prometheus at http://127\.0\.0\.1:1"):
        read_steps(Prometheus("http://127.0.0.1:1", 1), ERRORS, "new", "old", 0, 100)
