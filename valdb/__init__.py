"""valdb: game-data database layer for valBalance.

Modules are independent so a future builder/balancing app can import them directly:

- ``unity_items``  Item stats from Unity bundles (vanilla SoftRef bundles and bundles
                   embedded in mod DLLs).
- ``armory``       Valheim Armory config overlay (the mod rewrites its item stats at load).
- ``epicloot``     Epic Loot magic-effect and shardstone database; decodes, validates and
                   builds MagicItemComponent strings.
- ``build``        Builds ``db/items.yaml`` from the game and mod files.
- ``importer``     Reads an Enforcer character export, rebuilds every equipped item from the
                   database, and writes the player profile and weapon profiles.

The Enforcer export is treated as a layout of prefab names, qualities and effect strings.
Stats always come from the database; the export's values are only checked against it.
"""
