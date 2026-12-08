"""An explanation question must not silently turn into a different explanation."""
import pytest
from app import investigate as V
from app.db import DB
from app.retrieval import Retriever


@pytest.fixture(scope="module")
def dependencies():
    db = DB()
    return db, Retriever(db)


@pytest.mark.parametrize('function', [None, 'could_explain'])
def test_unknown_explanation_requests_clarification_without_checks(function, dependencies):
    inv = V.investigate('Could pay explain this?', {'site_id': 1, 'team_id': 4, 'as_of': '2026-09-15'},
                        mode='rules', db=dependencies[0], retriever=dependencies[1], function=function)
    assert inv['status'] == 'clarify'
    assert inv['answer'] is None
    assert inv['budget']['tool_calls'] == 0
    assert 'cannot identify' in inv['message']


def test_explicit_staffing_chip_keeps_the_requested_explanation(dependencies):
    inv = V.investigate('Could staffing explain this?', {'site_id': 1, 'team_id': 4, 'as_of': '2026-09-15'},
                        mode='rules', db=dependencies[0], retriever=dependencies[1], function='could_explain')
    assert inv['status'] == 'answered'
    assert inv['answer']['conclusion'].startswith('Staffing shortage:')
