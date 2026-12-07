"""Mocked safety gate tests: no network, no real hardware requests."""
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from scripts import benchmark_hf_models as b

def fixture(stage="SLEEPING",hardware=None,requested="zero-a10g",private=True,host="https://fixture.hf.space"):
    api=Mock()
    api.space_info.return_value=NS(private=private,host=host)
    api.get_space_runtime.return_value=NS(stage=stage,hardware=hardware,requested_hardware=requested)
    return api

def main():
    api=fixture()
    def awake(*args,**kwargs):
        api.get_space_runtime.return_value=NS(stage="RUNNING",hardware="zero-a10g",requested_hardware="zero-a10g")
    api.restart_space.side_effect=awake
    with patch.object(b.time,"sleep"):
        assert b.ensure_awake(api).host=="https://fixture.hf.space"
    api.restart_space.assert_called_once_with(repo_id=b.SPACE)
    api.request_space_hardware.assert_not_called()
    for kwargs in ({"private":False},{"requested":"a10g-large"},{"requested":None},{"hardware":"cpu-basic"},{"stage":"PAUSED"}):
        api=fixture(**kwargs)
        try:
            b.ensure_awake(api)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unsafe wake accepted")
        api.restart_space.assert_not_called()
        api.request_space_hardware.assert_not_called()
    for host in ("https://fixture.hf.space.evil.test","http://fixture.hf.space","https://user@fixture.hf.space","https://fixture.hf.space/path","https://fixtureXhfYspace",None):
        api=fixture(host=host)
        try:
            b.ensure_awake(api)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Invalid origin accepted")
        api.restart_space.assert_not_called()
    api=fixture(stage="RUNNING",hardware="zero-a10g")
    b.ensure_awake(api)
    api.restart_space.assert_not_called()
    api=fixture()
    with patch.object(b.time,"sleep"):
        try:
            b.ensure_awake(api)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Sleeping runtime incorrectly accepted")
    api=fixture(stage="RUNNING",hardware="a10g-large")
    try:
        b.check(api)
    except RuntimeError:
        pass
    else:
        raise AssertionError("Paid active hardware incorrectly accepted")
    print("ZeroGPU wake safety checks passed")

if __name__=="__main__":
    main()
