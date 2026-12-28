# SPDX-License-Identifier: MIT
"""The part of the package greenlet that the simulation uses, for Python in the browser.

Each greenlet has its own WebAssembly stack, which the browser suspends while another one runs (JavaScript Promise
Integration, in Chrome and Edge since version 137).
"""

import asyncio

from pyodide.ffi import run_sync


class greenlet:
    def __init__(self, run=None, parent=None):
        self._run, self._parent = run, parent
        self._started = run is None
        self._turn = None

    def switch(self):
        global _current
        before = _current
        before._turn = asyncio.Future()
        _current = self
        if self._started:
            self._turn.set_result(None)
        else:
            self._started = True
            self._task = asyncio.ensure_future(self._main())
        run_sync(before._turn)

    async def _main(self):
        global _current
        self._run()
        _current = self._parent
        self._parent._turn.set_result(None)


_current = greenlet()


def getcurrent():
    return _current
