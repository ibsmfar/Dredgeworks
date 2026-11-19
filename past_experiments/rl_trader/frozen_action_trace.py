"""Single-process diagnostic instrumentation of the unchanged rollout engine."""
from unittest.mock import patch
from . import trainer


def traced_rollout(*args, **kwargs):
    """Not thread-safe: use only in isolated, sequential evaluation processes."""
    events=[]
    original=trainer.ReplayEnvironment

    def factory(*a,**k):
        env=original(*a,**k)
        step=env.step
        def recorded_step(action):
            tokens=env.tokens
            before=env._position_state(env._decision_index).copy()
            result=step(action)
            event={key:value for key,value in result.info.items() if key!='equity_path'}
            event.update(action=int(action),actual_exposure_before=float(before[1]),
                         actual_exposure_after=float(env._position_state(env._decision_index)[1]),
                         token_change=float(env.tokens-tokens))
            events.append(event)
            return result
        env.step=recorded_step
        return env

    with patch.object(trainer,'ReplayEnvironment',factory):
        episode=trainer.rollout_episode(*args,**kwargs)
    return episode,events
