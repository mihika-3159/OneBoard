"""Identity selection must not trust an unverified API digest."""
import pytest
from scripts.verify_local_batch_s import MODEL,select_verified_pin
R="a"*64
L="b"*64
@pytest.mark.parametrize("observed",[R,L,"sha256:"+R,"sha256:"+L])
def test_only_verified_manifest_representations(observed):
    assert select_verified_pin([{"name":MODEL,"digest":observed}],R,L)==observed.removeprefix("sha256:")

@pytest.mark.parametrize("rows",[
    [{"name":MODEL,"digest":"c"*64}],
    [{"name":MODEL,"digest":"a"*12}],
    [{"name":"other:7b","digest":R}],
    [{"name":MODEL,"digest":R},{"name":MODEL,"digest":L}],
    [],None,
])
def test_unverified_or_ambiguous_identity_refused(rows):
    with pytest.raises(RuntimeError):
        select_verified_pin(rows,R,L)

def test_invalid_manifest_digest_refused():
    with pytest.raises(RuntimeError):
        select_verified_pin([{"name":MODEL,"digest":R}],"bad",L)
