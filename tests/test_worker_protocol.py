import json
import pytest
from xhs_assistant.integrations.cleaner import completed_results

def event(task_id,status):
    return json.dumps({'event':'complete','task_id':task_id,'status':status,
                       'result':{'task_id':task_id,'task_status':status}})

def test_worker_batch_exit_zero_does_not_hide_failed_item():
    results=completed_results(event('a','succeeded')+'\n'+event('b','failed'),{'a','b'})
    assert results['a']['task_status']=='succeeded'
    assert results['b']['task_status']=='failed'

@pytest.mark.parametrize('stdout',[
    '', event('a','succeeded'), event('a','succeeded')+'\n'+event('a','succeeded'),
    event('unknown','succeeded')])
def test_incomplete_duplicate_or_unknown_result_rejected(stdout):
    with pytest.raises(ValueError): completed_results(stdout,{'a','b'})
