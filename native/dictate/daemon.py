"""Stable desktop service entry point."""
from .platforms import load


if __name__ == '__main__':
    load('runtime').main()
