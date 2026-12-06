# Registry of the asset kinds shown in the DayZ tab (Item, Weapon, Vehicle, ...).
#
# Each kind lives in its own ui/kind_<name>.py module. At import it calls register_kind() with a
# Kind that says how the shared panels of ui/panel_dayz.py draw its steps:
#
#   1. Model      import button (centered as `center` says) and the Model field: shared
#   2. <setup>    kind.draw_setup(layout, context): what it is, vanilla template, options
#   3. Check      kind.check(context, report): fills an utilities.asset.Report; optional
#                 kind.draw_check(layout, context) for kind specific buttons (mark doors, ...)
#   4. Into Game  class / display name (shared), kind.draw_game(layout, context) for extra
#                 fields, the Create button (kind.create_operator; create_text may be a callable
#                 taking the context), kind.draw_after_create(layout, context) right below it,
#                 then Build Mod and Buldozer (shared)
#
# A kind keeps its own settings in a PropertyGroup on Scene.dzob_<name>; the shared ones (mod,
# model, class name, display name, description, weight) are on Scene.dzob_project.


KINDS = {}


class Kind():
    def __init__(self, key, setup_label, create_operator, create_text, create_icon='PACKAGE', center='GROUND',
                 draw_setup=None, draw_check=None, check=None, draw_game=None, draw_model=None, help_text="", draw_after_create=None):
        self.key = key
        self.setup_label = setup_label
        self.create_operator = create_operator
        self.create_text = create_text
        self.create_icon = create_icon
        self.center = center
        self.draw_setup = draw_setup
        self.draw_check = draw_check
        self.check = check
        self.draw_game = draw_game
        self.draw_model = draw_model
        self.help_text = help_text
        self.draw_after_create = draw_after_create

    def create_label(self, context):
        text = self.create_text
        return text(context) if callable(text) else (text or "Create")


def note(layout, text, icon='INFO'):
    """A hint wrapped to the width of the sidebar (a plain label is cut off with "...")."""

    from .tool_dayz import wrap_text
    col = layout.column(align=True)
    for index, line in enumerate(wrap_text(text)):
        col.label(text=line, icon=icon if index == 0 else 'BLANK1')
    return col


def register_kind(kind):
    KINDS[kind.key] = kind
    return kind


def get(context):
    return KINDS.get(context.scene.dzob_project.kind)
