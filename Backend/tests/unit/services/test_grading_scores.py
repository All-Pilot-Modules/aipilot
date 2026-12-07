import pytest
from app.services.grading_scores import rubric_percentage

CRITERIA = {k: {'weight': w} for k, w in [('accuracy',40),('completeness',30),('clarity',20),('depth',10)]}

def scores(values):
    return {k: {'score': s, 'out_of': CRITERIA[k]['weight']} for k,s in zip(CRITERIA,values)}

@pytest.mark.parametrize('values,expected', [([0,0,5,0],5),([5,5,5,2],17),([40,30,20,10],100)])
def test_recompute_from_criteria(values,expected):
    assert rubric_percentage(scores(values), CRITERIA) == expected

@pytest.mark.parametrize('value', [-1,41,float('nan'),float('inf')])
def test_reject_invalid_scores(value):
    with pytest.raises(ValueError):
        rubric_percentage(scores([value,30,20,10]),CRITERIA)

def test_missing_score_is_not_a_zero_grade():
    with pytest.raises(ValueError):
        rubric_percentage({}, CRITERIA)
