from pathlib import Path
import unittest
from rl_trader.return_tail_screen import arguments
from rl_trader import cli
from rl_trader.scaler import FeatureScaler


class ScreenPlanTests(unittest.TestCase):
    def test_budget_and_exploration_schedule(self):
        a=arguments(Path('/unused-test-output'),7)
        self.assertEqual(a.cycles*a.steps_per_cycle,1000)
        self.assertEqual(a.cycles,4)
        self.assertEqual(a.n_step,1)
        self.assertEqual(a.batch_size,8)
        self.assertEqual((a.epsilon_start,a.epsilon_end),(1.,.1))
        self.assertIs(cli.FeatureScaler,FeatureScaler)

    def test_isolated_optimizer_and_reload(self):
        import tempfile
        import numpy as np
        import torch
        from rl_trader.config import AgentConfig, EnvironmentConfig
        from rl_trader.environment import POSITION_FEATURE_NAMES
        from rl_trader.experimental_tail_scaler import ReturnTailScaler
        from rl_trader.replay import ExperienceEpisode, PersistentReplayBuffer
        from rl_trader.trainer import Trainer
        torch.set_num_threads(1)
        scaler=ReturnTailScaler(FeatureScaler(('a','return_1s','c'),
            np.zeros(3,np.float32),np.array([1,.001,1],np.float32)))
        with tempfile.TemporaryDirectory(prefix='rl-tail-integration-') as folder:
            root=Path(folder)
            replay=PersistentReplayBuffer(root/'replay')
            try:
                frames=np.zeros((6,30,3),np.float32)
                frames[:,:,1]=np.array([0,.001,.05,.5,-.5,0],np.float32)[:,None]
                positions=np.zeros((6,len(POSITION_FEATURE_NAMES)),np.float32)
                replay.add(ExperienceEpisode('synthetic-tail','synthetic-tail','unit',frames,
                    positions,np.zeros(6,np.int64),np.zeros(6,np.float32),
                    np.array([False]*5+[True]),complete=True))
                trainer=Trainer(3,EnvironmentConfig(),AgentConfig(feature_hidden=8,
                    recurrent_hidden=12,position_hidden=4,quantiles=7,batch_size=1,
                    burn_in_steps=1,unroll_steps=3,n_step=1),replay,root/'models','cpu',scaler)
                metrics=trainer.train_step(importance_beta=1.)
                self.assertTrue(np.isfinite(metrics['loss']))
                checkpoint=trainer.save_checkpoint(root/'unit.pt')
                scaler.save(root/'scaler.npz')
                model,_=cli._load_policy(checkpoint,3,torch.device('cpu'))
                restored=ReturnTailScaler.load(root/'scaler.npz')
                f=torch.from_numpy(scaler.transform(frames[3]))
                p=torch.from_numpy(positions[3])
                expected=trainer.online.greedy_action(f,p)[2]
                actual=model.greedy_action(torch.from_numpy(restored.transform(frames[3])),p)[2]
                self.assertTrue(torch.equal(expected,actual))
            finally:
                replay.close()


if __name__=='__main__': unittest.main()
