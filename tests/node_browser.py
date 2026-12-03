"""Ambient empty local browser for Node import fixtures, without auth stubs."""

# Included only by non-Telegram import fixtures; page_blocks.run is unchanged.
EMPTY_WINDOW = "const window=Object.assign(new EventTarget(),{location:new URL('http://127.0.0.1/')});\n"
