"""Parking selection and ordinary defense-view navigation."""


class ArtilleryEditorMixin:
    def _parking_items(self):
        deleted=set(self.entry().get('deleted_positions',()))
        rows={p['id']:p for p in self.spg_defaults}
        rows.update((p['id'],p) for p in self.entry()['positions'])
        return [p for p in rows.values() if p['team']==self.team and p['id'] not in deleted]

    def edit_defense(self):
        if not (self._selected_parent() or {}).get('defense'):return
        self.network_mode='' if self.network_mode=='defense' else 'defense'
        self.wait_edit=False;self.selected_point=0;self.selected_wait=None
        self._refresh_properties();self.redraw()
