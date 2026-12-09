"""Bot rotation sweeps read the live sequential roster natively."""
import unittest

import test_port_0922_bot_runtime as fixture
import bot_descriptor_resolvers
import native_host


def setUpModule():
    native_host.install_module()


class RotationNeighboursTests(unittest.TestCase):
    setUp = fixture.BotRuntimeTests.setUp
    tearDown = fixture.BotRuntimeTests.tearDown

    def test_each_rotation_query_reads_prior_actor_mutations(self):
        queries = []
        real = native_host.load().rotation_current

        def observed(*args):
            # This test inspects only the query the extension receives.
            queries.append((args[6], [(actor, raw['x'], raw['yaw'])
                                      for actor, raw in args[5]]))
            return real(*args)
        native_host.install(self).script('rotation_current', observed)
        runtime = native_host.bot_runtime(self, self.module.BotRuntime, 1, **bot_descriptor_resolvers.resolvers())
        runtime.states = dict((index, dict(id=index, x=float(index), y=0.0,
                                           z=0.0, yaw=0.0, half_length=3.5,
                                           half_width=1.7,
                                           collision_shape=bot_descriptor_resolvers.SHAPE))
                              for index in range(29))
        for actor, source in runtime.states.items():
            runtime._rotation_fraction_for(
                source, self.module._position(source), 0.0, 0.5, [])
            source.update(x=source['x'] + 100.0, yaw=.7)
        self.assertEqual(29, len(queries))
        for actor, (source_id, roster) in enumerate(queries):
            # The complete live roster, including every earlier actor's new
            # pose; the extension itself skips the querying actor.
            self.assertEqual(actor, source_id)
            self.assertEqual([(key, float(key) + (100.0 if key < actor else 0.0),
                               .7 if key < actor else 0.0) for key in range(29)],
                             roster)


if __name__ == '__main__':
    unittest.main()
