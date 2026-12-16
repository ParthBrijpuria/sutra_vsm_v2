

def test_ls_recursive_is_not_destructive():
    from sutra.orchestrator.signals import dangerous
    assert dangerous("Bash", "ls -R units/root/u-contact") is None
    assert dangerous("Bash", "rm -rf build") == "destructive"
