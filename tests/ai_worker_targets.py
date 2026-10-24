"""Spawn-safe offline workers: never perform networking or open user data."""
import os
import time
from pathlib import Path


def hangs(pipe, config, arguments):
    marker = Path(arguments[1])
    marker.with_suffix('.pid').write_text(str(os.getpid()), encoding='ascii')
    time.sleep(30)
    marker.write_text('late result', encoding='ascii')
    pipe.send(('ok', 'late result'))


def returns(pipe, config, arguments):
    pipe.send(('ok', arguments[1]))
    pipe.close()


def exits(pipe, config, arguments):
    pipe.close()


def initialization_fails(pipe, config, arguments):
    from xhs_assistant import ai_client
    from xhs_assistant.ai_worker import _request_child
    def fail(config):
        raise OSError('sensitive provider text '+config['api_key'])
    ai_client.ChatClient = fail
    _request_child(pipe, config, arguments)
