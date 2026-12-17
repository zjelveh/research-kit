"""The kit's reader of a .bib entry's fields (source library spec §4.2): braces and quotes matched, #-joined parts, one
entry's damage kept from the next; and plain(), a title without its TeX."""
import pytest

from build_fixture import write
from check_bib import bib_fields, plain

BIB = r"""@string{press = {Town Press}}
@article{smith2019,
  Title = {Widgets in {Small} Towns: A {"}Field{"} Study},
  author = "Jane {"}J{"} Smith and Ann Poe",
  DOI = {10.1234/w.1}, url={https://example.org/w?a=1,2},
  year = 2019
}
@book(roe2001, title = "Gizmos, " # {a History} # " of Sorts", publisher = press, year = 2001)
@misc{broken2000, title = {Never {closed, year = 2000
@misc{after2010, title = {After the broken one}, note = {x = {y}}}
"""


def test_fields_of_each_entry(tmp_path):
    got = bib_fields([write(tmp_path / "refs.bib", BIB)])
    assert list(got) == ["smith2019", "roe2001", "broken2000", "after2010"]
    smith = got["smith2019"]
    assert smith["title"] == 'Widgets in {Small} Towns: A {"}Field{"} Study' and smith["doi"] == "10.1234/w.1"
    assert smith["url"] == "https://example.org/w?a=1,2" and smith["year"] == "2019"
    assert smith["author"] == 'Jane {"}J{"} Smith and Ann Poe'
    assert got["roe2001"] == {"title": "Gizmos, a History of Sorts", "publisher": "press", "year": "2001"}
    assert got["after2010"]["title"] == "After the broken one"            # the damage stops at the next entry


@pytest.mark.parametrize("value,text", [
    (r"{Widgets} and \emph{Gizmos}", "Widgets and Gizmos"), (r"M{\"u}ller \& S{\o}n", "Muller & Søn"),
    (r"\'{E}tudes fran\c{c}aises", "Etudes francaises"), (r"Ho\v{s}ek and na\"{\i}ve towns", "Hosek and naive towns"),
    (r"Stra{\ss}e~12 {\AA}s", "Straße 12 Ås"), ("The $n$-th town", "The n-th town"),
    (r"A \textbf{b} C \LaTeX{} d", "A b C d")])
def test_plain(value, text):
    assert plain(value) == text
