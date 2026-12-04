"""Checkout preparation leaves the caller's selected owner Page alive."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import magento_cart_agent as cart
from tests.test_magento_cart_browser import local_shop, browser_config

pytestmark = pytest.mark.browser


@pytest.mark.parametrize('changed',[False,True])
def test_checkout_handoff_keeps_owner_and_rejects_changed_binding(local_shop,tmp_path,monkeypatch,changed):
    async def run():
        cfg=browser_config(tmp_path)
        cfg.screenshot_dir=str(tmp_path)
        async with cart.launch_browser(cfg) as (context,bridge,endpoint):
            selected=await context.new_page()
            await selected.goto(f'http://127.0.0.1:{local_shop}/checkout')
            foreign=await context.new_page()
            await foreign.goto(f'http://127.0.0.1:{local_shop}/shopify')
            binding=await cart.checkout_page_binding(context,selected)
            async def finalize(result,config,endpoint,index,observer):
                result['status']='success'
                observer.capture.binding=dict(binding,loader_id='OLD') if changed else binding
            monkeypatch.setattr(cart,'finalize_url',finalize)
            monkeypatch.setattr(cart,'agent_target_page',AsyncMock(return_value=selected))
            monkeypatch.setattr(cart,'run_observed',AsyncMock(return_value=None))
            monkeypatch.setattr(cart,'build_agent',lambda *args: object())
            result,page=await cart.prepare_checkout_in_context(cfg,f'http://127.0.0.1:{local_shop}',1,context,bridge,endpoint)
            assert result['status']=='success'
            assert page is (None if changed else selected)
            assert not selected.is_closed() and not foreign.is_closed()
            assert cart.CURRENT_URL=='' and cart.CDP_URL==''
    asyncio.run(run())
