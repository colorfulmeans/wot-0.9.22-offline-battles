from pathlib import Path
import sys
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
CLIENT_SCRIPTS = ROOT / 'src' / 'res' / 'scripts' / 'client'
sys.path.insert(0, str(CLIENT_SCRIPTS))

from gui.mods.offline_lan_0922.battle_runtime import BattleRuntime


class _Consumables(object):

    def __init__(self, installed):
        self._installed = tuple(installed)

    def getInstalledItems(self):
        return self._installed


class WorkerGarageLoadoutTests(unittest.TestCase):

    @staticmethod
    def _battle(worker):
        battle = BattleRuntime.__new__(BattleRuntime)
        battle._worker_mode = bool(worker)
        battle._replay_mode = False
        battle._start_message = None
        battle._runtime = types.SimpleNamespace(
            compatibility=types.SimpleNamespace(garage_state=lambda: None))
        battle._garage_loadout = None
        battle._arena_type = types.SimpleNamespace(
            vehicleCamouflageKind='summer')
        return battle

    @staticmethod
    def _garage_item(crew=()):
        descriptor = types.SimpleNamespace(
            type=types.SimpleNamespace(name='china:Ch37_WZ111G_FT'),
            makeCompactDescr=lambda: b'wz111g-ft-fitting')
        return types.SimpleNamespace(
            shells=(types.SimpleNamespace(intCD=101, count=30),),
            equipment=types.SimpleNamespace(
                regularConsumables=_Consumables(('ration', 'repair-kit'))),
            crew=tuple(crew),
            descriptor=descriptor,
            getBonusCamo=lambda: types.SimpleNamespace(id=37),
            getOutfit=lambda unused_season: types.SimpleNamespace(
                strCompactDescr=b'wz111g-ft-outfit'))

    @staticmethod
    def _client_modules(item):
        current_vehicle = types.ModuleType('CurrentVehicle')
        current_vehicle.g_currentVehicle = types.SimpleNamespace(
            isPresent=lambda: True, item=item)
        items = types.ModuleType('items')
        items.__path__ = []
        components = types.ModuleType('items.components')
        components.__path__ = []
        c11n_constants = types.ModuleType(
            'items.components.c11n_constants')

        class SeasonType(object):

            @staticmethod
            def fromArenaKind(unused_kind):
                return 1

        c11n_constants.SeasonType = SeasonType
        return {
            'CurrentVehicle': current_vehicle,
            'items': items,
            'items.components': components,
            'items.components.c11n_constants': c11n_constants,
        }

    def test_worker_ignores_every_field_from_its_unrelated_garage_item(self):
        item = self._garage_item(crew=((0, 'commander'), (1, 'driver')))
        battle = self._battle(worker=True)

        with mock.patch.dict(sys.modules, self._client_modules(item)):
            snapshot = battle._garage_loadout_snapshot()

        self.assertIsNone(snapshot['shells'])
        self.assertIsNone(snapshot['camouflage_id'])
        self.assertEqual('', snapshot['outfit'])
        self.assertIsNone(snapshot['fitting'])
        self.assertEqual((), snapshot['personal_mission_ids'])

    def test_visible_client_keeps_every_field_from_its_mounted_vehicle(self):
        crew = ((0, 'commander'), (1, 'loader'))
        item = self._garage_item(crew=crew)
        battle = self._battle(worker=False)

        with mock.patch.dict(sys.modules, self._client_modules(item)):
            snapshot = battle._garage_loadout_snapshot()

        self.assertEqual({101: 30}, snapshot['shells'])
        self.assertEqual(
            ['camouflage_id', 'crew_group', 'fitting', 'outfit',
             'personal_mission_ids', 'shell_order', 'shells'],
            sorted(snapshot))
        self.assertEqual(37, snapshot['camouflage_id'])
        self.assertEqual(b'wz111g-ft-outfit', snapshot['outfit'])
        self.assertEqual(
            (b'wz111g-ft-fitting', 'china:Ch37_WZ111G_FT'),
            snapshot['fitting'])
        self.assertEqual((), snapshot['personal_mission_ids'])



if __name__ == '__main__':
    unittest.main()
