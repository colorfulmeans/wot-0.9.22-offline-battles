"""Install a test engine bundle on a constructed BattleRuntime."""


def with_runtime(battle, runtime):
    """Give ``battle`` the bundle production ``start`` loads for itself."""
    battle._runtime = runtime
    return battle
