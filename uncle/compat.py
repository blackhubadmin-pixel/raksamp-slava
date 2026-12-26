"""Константы вместо br_side/samp_side из rip (значения взяты из PyRakBR)."""


class BrRpc:
    PICKED_UP_INTERACT = 413
    PICKED_UP_PICKUP = 436
    # Ниже — только внутренние метки событий, по сети они не отправляются.
    SCR_DIALOG_BOX = -1
    CREATE_PICKUP = -2
    DESTROY_PICKUP = -3
    SCR_SET_INTERIOR = -4


class BrRel:
    RELIABLE = "reliable"
    UNRELIABLE_SEQUENCED = "unreliable_sequenced"


class SampID:
    PLAYER_SYNC = 0x1E
    VEHICLE_SYNC = 0x22


def parse_show_dialog(dialog):
    return dialog
