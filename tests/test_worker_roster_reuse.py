"""Membership reuse must retain current sequential collision poses."""
import unittest
from types import SimpleNamespace
from unittest import mock
from test_port_0922_bot_ammo import _load_bot_runtime
import bot_descriptor_resolvers
import native_host


class WorkerRosterTests(unittest.TestCase):
    def test_ordinary_worker_executes_orders_without_freezing_diagnostic_snapshots(self):
        native_host.install(self)
        from test_port_0922_bot_runtime import BotRuntimeTests
        fixture=BotRuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.tearDown)
        runtime=fixture.runtime
        list(runtime.battle_start(fixture.start))
        runtime._server_orders[11]={'combat_mode':'route','fire_allowed':False,
            'move_position':(0.,0.,100.),'face_position':(0.,0.,100.)}
        runtime._server_order_tokens[11]=1
        with mock.patch.object(fixture.module,'detailed_enabled',return_value=False), \
             mock.patch.object(fixture.module,'_order_evidence',side_effect=AssertionError('unused diagnostic snapshot')) as evidence:
            list(runtime.update(.1,1.))
        evidence.assert_not_called()
        self.assertTrue(fixture.adapters[0].server_orders)

    def test_native_rotation_shares_membership_but_observes_mutated_peer_pose(self):
        native_host.install(self)
        module=_load_bot_runtime()
        from gui.mods.offline_lan_0922 import native_math
        state={'id':1,'x':0.,'y':0.,'z':0.,'yaw':0.,'alive':True,
               'collision_shape':bot_descriptor_resolvers.SHAPE}
        peer=dict(state,id=2,x=1.)
        class States(dict):
            def items(self):raise AssertionError('membership rebuilt inside rotation')
        owner=SimpleNamespace(states=States({1:state,2:peer}))
        roster=((1,state),(2,peer)); seen=[]; fractions=[]
        call=native_math.call
        def native(name,*args):
            self.assertIs(roster,args[-2])
            seen.append(args[-2][1][1]['x'])
            return call(name,*args)
        with mock.patch.object(native_math,'call',side_effect=native):
            for x in (3.,9.):
                peer['x']=x
                fractions.append(module.BotRuntime._rotation_fraction_for(
                    owner,state,(0.,0.,0.),0.,.5,(),current_roster=roster))
        self.assertEqual([3.,9.],seen)
        # The extension sweeps the current peer pose: 3 m abeam blocks the
        # turn at once, 9 m away it is clear.
        self.assertLess(fractions[0],.01)
        self.assertEqual(1.,fractions[1])


if __name__=='__main__':unittest.main()
