import asyncio

from app.services.engine import Engine


def test_idle_only_update():
    async def run():
        engine = Engine(None, None, None)
        engine._active[42] = asyncio.current_task()
        assert not await engine.reserve_update()
        assert not engine._stop.is_set()
        engine._active.clear()
        assert await engine.reserve_update()
        assert not await engine.reserve_update()
        assert await engine.schedule_once() == []

    asyncio.run(run())
