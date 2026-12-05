"""The Etsy integration's plugin for ha-agent-qa: the fake bridge's tools, the
config flow in proxy mode, the test dashboard, and what the agent needs to know
about Etsy data."""

from __future__ import annotations

import asyncio
import json
import time

from ha_agent_qa import Plugin, check, tool

PROXY_URL = "http://fake-etsy:8000"  # service name and container port on the test network
API_KEY = "qa-fake-api-key"  # invented; the same values are set in compose.fake.yml
HMAC_SECRET = "qa-fake-hmac-secret"
QA_EVENT = "etsyapp_qa_automation_ran"
# Entity ids carry the device (shop) name on current HA, so the dashboard looks
# them up by unique_id ("<entry_id>_<key>"). The fallback is what the default
# scenario's shop (FernleafStudio) gets, for cores that don't pass entities.
FALLBACK_PREFIX = "sensor.fernleafstudio_etsy_"
UNIQUE_KEYS = {"shop_info": "shop_info", "active_listings": "active_listings",
               "recent_orders": "recent_orders", "last_order": "last_order",
               "pending_orders": "pending_orders", "shop_statistics": "shop_stats"}

NOTES = f"""The integration is set up in proxy mode against a fake Etsy bridge you control. \
Every shop, order and buyer in it is invented. It polls every 5 minutes, so every tool \
that changes data refreshes Home Assistant for you. The data is a list of shops; the \
config entry follows the first one (shop_id 40000001).

Tools: list_scenarios / load_scenario replace everything with prepared data; \
show_fake_data shows what the bridge holds; add_order puts a new paid order on top; \
update_shop changes shop fields (review_count, review_average, currency_code, \
is_vacation, ...); set_listing_quantity changes stock; set_shop_data replaces it all \
with your own Etsy-shaped data; set_api_failure makes the bridge fail; set_options \
changes the entry's options (stock_threshold, display limits), which reloads the entry; \
call_service with domain etsyapp calls refresh_data, get_shop_stats (return_response) or \
fire_test_event; \
create_trigger_automation makes an automation on the shop's device trigger \
(new_order, new_review, low_stock) whose action fires a "{QA_EVENT}" event.

Events: the integration fires etsyapp_new_order, etsyapp_new_review and \
etsyapp_low_stock on the bus by comparing each poll with the previous one, in memory. \
Use capture_events to see them, and capture_events with event_type="{QA_EVENT}" to \
see that an automation ran. fire_test_event fires a synthetic event: it proves the \
automation wiring, not that a change in the data is detected.

Money is an object {{"amount": 3200, "divisor": 100, "currency_code": "USD"}} = 32.00 \
USD. Zero-decimal currencies such as JPY use divisor 1. Timestamps (*_timestamp) are \
Unix seconds; in data you send, "{{{{now-3d}}}}" becomes the Unix time three days ago \
(units m, h, d), and "{{{{now|%Y-%m-%d}}}}" a formatted string. A receipt (order) looks \
like {{"receipt_id", "buyer_user_id", "name" (buyer, may be null), "status": "Paid", \
"is_paid", "is_shipped", "created_timestamp", "message_from_buyer", "is_gift", \
"gift_message", "subtotal", "grandtotal", "total_shipping_cost", "total_tax_cost", \
"transactions": [{{"transaction_id", "listing_id", "title", "quantity", "price", "sku", \
"variations": [{{"formatted_name", "formatted_value"}}], "created_timestamp"}}], \
"_payment": {{"amount_gross", "amount_fees", "amount_net"}} (fake only, served by the \
payments endpoint)}}. Paid and unshipped orders are "pending".

While a 429 failure is set, each refresh takes about 15 seconds because the \
integration backs off and retries; set_api_failure waits for that. Clear failures with \
status 0 before moving on. The dashboard has the cards from the repo's examples/ \
folder plus entity cards; view_card reads them all."""


def _money(amount: int, currency: str, divisor: int) -> dict:
    return {"amount": amount, "divisor": divisor, "currency_code": currency}


class EtsyPlugin(Plugin):
    # Config flow: connection mode -> proxy details -> (shop choice if several).

    async def add_entry(self, ctx) -> None:
        flow = await ctx.ha.rest("POST", "/api/config/config_entries/flow", {"handler": self.config.domain})
        answers = {
            "connection_mode": {"connection_mode": "proxy"},
            "proxy_config": {"proxy_url": PROXY_URL, "proxy_api_key": API_KEY, "hmac_secret": HMAC_SECRET},
            "proxy_shop_selection": {"shop_id": "40000001"},
        }
        for _ in range(4):
            if flow.get("type") != "form":
                break
            step = flow.get("step_id")
            if step not in answers or flow.get("errors"):
                break
            flow = await ctx.ha.rest("POST", f"/api/config/config_entries/flow/{flow['flow_id']}", answers.pop(step))
        if flow.get("type") != "create_entry":
            raise RuntimeError(f"config flow stopped at step {flow.get('step_id')}: {flow.get('errors')} {flow}")

    # Dashboard: built-in cards only. The first two mirror examples/.

    def dashboard(self, entities: list[dict] | None = None) -> dict:
        recent_sales = (
            "**Recent sales**\n"
            "{% set transactions = state_attr('{E}recent_orders', 'recent_transactions') %}\n"
            "{% if transactions %}\n"
            "{% for tx in transactions[:5] %}\n"
            "{%- set title = tx.title if tx.title|length <= 38 else tx.title[:36] ~ '…' -%}\n"
            "{%- set ts = (strptime(tx.created_date, '%Y-%m-%d %H:%M:%S', default=none) | as_local | as_timestamp)"
            " if tx.created_date else 0 -%}\n"
            "{%- set ago = (now() | as_timestamp) - ts if ts else 0 -%}\n"
            "{%- if ts and ago < 3600 -%}{%- set when = (ago // 60) | int ~ 'm' -%}\n"
            "{%- elif ts and ago < 86400 -%}{%- set when = (ago // 3600) | int ~ 'h' -%}\n"
            "{%- elif ts and ago < 172800 -%}{%- set when = 'yesterday' -%}\n"
            "{%- elif ts -%}{%- set when = (ts | timestamp_custom('%b %e')) | trim -%}\n"
            "{%- else -%}{%- set when = tx.created_date -%}\n"
            "{%- endif -%}\n"
            "- **{{ title }}** — {{ tx.price_currency }}{{ '%.2f' | format(tx.price_amount) }}"
            "{% if tx.quantity and tx.quantity > 1 %} × {{ tx.quantity }}{% endif %} *· {{ when }}*\n"
            "{% endfor %}\n"
            "{% else %}\n"
            "*No recent transactions yet.*\n"
            "{% endif %}\n"
        )
        example_card = {"type": "vertical-stack", "cards": [
            {"type": "markdown", "content": "## {{ states('{E}shop_info') }}"},
            {"type": "horizontal-stack", "cards": [
                {"type": "markdown", "content": (
                    "### {{ state_attr('{E}shop_statistics', 'shop_currency') | default('$') }}"
                    "{{ state_attr('{E}recent_orders', 'total_recent_revenue') | default('0.00') }}\n"
                    "*Recent revenue*")},
                {"type": "markdown", "content": (
                    "### ⭐ {{ state_attr('{E}shop_statistics', 'average_rating') | default(0) | round(1) }}\n"
                    "*{{ state_attr('{E}shop_statistics', 'total_reviews') | default(0) }} reviews*")},
            ]},
            {"type": "markdown", "content": recent_sales},
        ]}
        glance = {"type": "glance", "title": "Etsy at a glance", "entities": [
            {"entity": "{E}active_listings", "name": "Listings"},
            {"entity": "{E}recent_orders", "name": "Recent"},
            {"entity": "{E}shop_statistics", "name": "Sales"},
        ]}
        pending = {"type": "markdown", "title": "Pending orders", "content": (
            "{% set p = state_attr('{E}pending_orders', 'pending') or [] %}"
            "{{ states('{E}pending_orders') }} pending"
            "{% set oldest = state_attr('{E}pending_orders', 'oldest_order_date') %}"
            "{% if oldest %}, oldest {{ oldest }}{% endif %}\n"
            "{% for o in p %}\n- #{{ o.receipt_id }} {{ o.order_date }} · {{ o.item_count }} item(s) · "
            "{{ o.currency_code }} {{ o.grandtotal | default(o.order_total) }}{% if o.buyer_name %} · "
            "{{ o.buyer_name }}{% endif %}\n{% endfor %}")}
        last_order = {"type": "markdown", "title": "Last order", "content": (
            "{% set a = states.{E}last_order.attributes %}"
            "#{{ a.receipt_id }} on {{ a.order_date }}: {{ a.item_count }} line(s), {{ states('{E}last_order') }} unit(s)\n"
            "Total {{ a.currency_code }} {{ a.grandtotal }} (items {{ a.order_total }}, shipping "
            "{{ a.total_shipping_cost }}, tax {{ a.total_tax_cost }}), net {{ a.amount_net }}\n"
            "{% for i in a['items'] or [] %}\n- {{ i.title }} × {{ i.quantity }} @ {{ i.price_currency }} "
            "{{ i.price_amount }}{% for v in i.variations %} ({{ v.property }}: {{ v.value }}){% endfor %}\n{% endfor %}")}
        sensors_card = {"type": "entities", "title": "Etsy sensors", "entities": [
            "{E}shop_info", "{E}active_listings", "{E}recent_orders",
            "{E}last_order", "{E}pending_orders", "{E}shop_statistics"]}
        config = {"views": [{"title": "Etsy", "path": "etsy",
                             "cards": [example_card, glance, pending, last_order, sensors_card]}]}
        text = json.dumps(config)
        for key, unique in UNIQUE_KEYS.items():
            found = next((e["entity_id"] for e in entities or []
                          if str(e.get("unique_id", "")).endswith(f"_{unique}")), FALLBACK_PREFIX + key)
            text = text.replace("{E}" + key, found)
        return json.loads(text)

    def prompt_notes(self) -> str:
        return NOTES

    # Refresh: settled once the poll's last call (pending receipts) succeeded, or
    # once a failed poll has gone quiet (longer when 429 backoff is in play).

    async def before_refresh(self, ctx) -> int:
        return len(await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/requests"))

    async def is_settled(self, ctx, marker: int) -> bool:
        requests = (await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/requests"))[marker:]
        if any(r["endpoint"] == "receipts" and r["query"].get("was_shipped") == "false" and r["status"] == 200
               for r in requests):
            return True
        failed = [r for r in requests if r["status"] >= 400]
        if not failed:
            return False
        quiet = time.time() - _epoch(requests[-1]["time"])
        return quiet >= (9 if any(r["status"] == 429 for r in failed) else 2)

    async def _data(self, ctx) -> dict:
        return await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/data")

    async def _put(self, ctx, shops: list, tool_name: str) -> dict:
        result = await ctx.fetch("POST", f"{ctx.url('fake')}/_admin/data", shops)
        ctx.data_source(tool_name, made_by_agent=True)  # its FAILs are marked in the report
        await ctx.refresh()
        return result

    # Tools

    @tool
    async def list_scenarios(self, ctx):
        """Names and descriptions of the prepared data sets for the fake Etsy bridge."""
        return await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/scenarios")

    @tool
    async def load_scenario(self, ctx, name: str):
        """Replace all shop data with a prepared scenario and refresh Home Assistant. Returns what the integration should show for this data ("expected"): test those first and take them as given.

        Args:
            name: a name from list_scenarios
        """
        result = await ctx.fetch("POST", f"{ctx.url('fake')}/_admin/scenario/{name}")
        ctx.data_source(f"scenario {name}")
        await ctx.refresh()
        return result

    @tool
    async def show_fake_data(self, ctx, include_receipts: bool = True):
        """What the fake bridge currently holds, with date tokens already turned into Unix times, plus any failure that is set.

        Args:
            include_receipts: false to leave the orders out and keep the answer short
        """
        data = await self._data(ctx)
        if not include_receipts:
            for shop in data["shops"]:
                shop["receipts"] = f"{len(shop.get('receipts', []))} receipts (left out)"
        return data

    @tool
    async def set_shop_data(self, ctx, shops: list[dict]):
        """Replace everything the fake bridge holds with this data and refresh Home Assistant. The entry follows the first shop, so keep shop_id 40000001 first.

        Args:
            shops: a list of {"shop": {...}, "listings": [...], "receipts": [...]} in Etsy API v3 shapes
        """
        return await self._put(ctx, shops, "set_shop_data")

    @tool
    async def update_shop(self, ctx, fields: dict):
        """Change fields of the first shop's shop object (for example review_count, review_average, currency_code, is_vacation, transaction_sold_count) and refresh Home Assistant.

        Args:
            fields: the fields to set
        """
        shops = (await self._data(ctx))["shops"]
        shops[0]["shop"].update(fields)
        await self._put(ctx, shops, "update_shop")
        return {"shop": shops[0]["shop"]}

    @tool
    async def set_listing_quantity(self, ctx, listing_id: int, quantity: int, active: bool = True):
        """Set a listing's stock in the first shop and refresh Home Assistant. Inactive listings drop off the active feed, as sold-out ones do on Etsy.

        Args:
            listing_id: a listing_id from show_fake_data
            quantity: the new quantity
            active: false to take the listing off the active feed (state "sold_out")
        """
        shops = (await self._data(ctx))["shops"]
        listing = next((l for l in shops[0]["listings"] if l["listing_id"] == listing_id), None)
        if listing is None:
            raise ValueError(f"no listing {listing_id}; ids: {[l['listing_id'] for l in shops[0]['listings']]}")
        listing["quantity"] = quantity
        listing["state"] = "active" if active else "sold_out"
        await self._put(ctx, shops, "set_listing_quantity")
        return {"listing": listing}

    @tool
    async def add_order(self, ctx, items: list[dict], shipped: bool = False, buyer_name: str | None = None,
                        minutes_ago: int = 0, message_from_buyer: str | None = None, gift_message: str | None = None,
                        reduce_stock: bool = True):
        """Put a new paid order on top of the first shop's orders and refresh Home Assistant. Prices and currency come from the listings. Returns the receipt as stored.

        Args:
            items: one per line, {"listing_id": int, "quantity": int, "variations": [{"formatted_name": "Colour", "formatted_value": "Sage"}] (optional)}
            shipped: true for an order that has already shipped (then it is not pending)
            buyer_name: invented buyer name, or none for a buyer who hides it
            minutes_ago: how long ago it was placed
            message_from_buyer: optional note from the buyer
            gift_message: optional gift message (marks the order as a gift)
            reduce_stock: also lower each listing's quantity by what was bought
        """
        shops = (await self._data(ctx))["shops"]
        shop = shops[0]
        listings = {l["listing_id"]: l for l in shop["listings"]}
        all_receipts = [r for s in shops for r in s.get("receipts", [])]
        receipt_id = max([r["receipt_id"] for r in all_receipts] + [9100009000]) + 1
        txn_id = max([t["transaction_id"] for r in all_receipts for t in r.get("transactions") or []] + [9200009000]) + 1
        when = int(time.time()) - minutes_ago * 60
        buyer = 30009000 + receipt_id % 1000
        txns, subtotal = [], 0
        currency, divisor = shop["shop"].get("currency_code", "USD"), 100
        for n, item in enumerate(items):
            listing = listings.get(item["listing_id"])
            if listing is None:
                raise ValueError(f"no listing {item['listing_id']}; ids: {list(listings)}")
            qty = int(item.get("quantity", 1))
            price = listing["price"]
            currency, divisor = price["currency_code"], price.get("divisor") or 100
            subtotal += price["amount"] * qty
            txns.append({"transaction_id": txn_id + n, "receipt_id": receipt_id, "buyer_user_id": buyer,
                         "listing_id": listing["listing_id"], "title": listing["title"], "sku": item.get("sku", ""),
                         "quantity": qty, "price": price, "variations": item.get("variations", []),
                         "created_timestamp": when, "updated_timestamp": when})
            if reduce_stock:
                listing["quantity"] = max(0, listing["quantity"] - qty)
        shipping = 500 if divisor == 100 else 800
        gross = subtotal + shipping
        fees = round(gross * 0.095)
        receipt = {
            "receipt_id": receipt_id, "buyer_user_id": buyer, "name": buyer_name, "status": "Completed" if shipped else "Paid",
            "is_paid": True, "is_shipped": shipped, "created_timestamp": when, "updated_timestamp": when,
            "message_from_buyer": message_from_buyer, "is_gift": bool(gift_message), "gift_message": gift_message,
            "subtotal": _money(subtotal, currency, divisor), "total_shipping_cost": _money(shipping, currency, divisor),
            "total_tax_cost": _money(0, currency, divisor), "discount_amt": _money(0, currency, divisor),
            "grandtotal": _money(gross, currency, divisor), "transactions": txns,
            "_payment": {"receipt_id": receipt_id, "amount_gross": _money(gross, currency, divisor),
                         "amount_fees": _money(fees, currency, divisor), "amount_net": _money(gross - fees, currency, divisor)},
        }
        shop["receipts"].insert(0, receipt)
        shop["shop"]["transaction_sold_count"] = shop["shop"].get("transaction_sold_count", 0) + sum(t["quantity"] for t in txns)
        await self._put(ctx, shops, "add_order")
        return {"receipt": receipt, "orders_in_shop": len(shop["receipts"])}

    @tool
    async def set_api_failure(self, ctx, status: int = 0, endpoint: str | None = None, times: int | None = None):
        """Make the fake bridge fail with an HTTP status, then refresh Home Assistant and wait until the integration has finished retrying. Data is kept and comes back once failures are cleared.

        Args:
            status: HTTP status such as 401, 403, 404, 429 (sent with Retry-After: 60) or 500; 0 clears every failure
            endpoint: only this endpoint: shops, shop, listings, receipts (both the recent and the pending fetch), payments or transactions; none for all
            times: fail only this many calls, then work again; none for every call
        """
        if status:
            ctx.expect_errors(True)  # errors logged while the bridge fails are on purpose, not a failed run
        result = await ctx.fetch("POST", f"{ctx.url('fake')}/_admin/fail",
                                 {"status": status or None, "endpoint": endpoint, "times": times})
        marker = await self.before_refresh(ctx)
        ids = [e["entity_id"] for e in await ctx.entities() if not e.get("disabled_by")]
        await ctx.ha.rest("POST", "/api/services/homeassistant/update_entity", {"entity_id": ids})
        start = time.time()
        while time.time() - start < 45:
            await asyncio.sleep(1)
            if await self.is_settled(ctx, marker):
                await asyncio.sleep(1)
                break
        if not status:
            ctx.expect_errors(False)
        requests = (await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/requests"))[marker:]
        return {**result, "settled_after_s": round(time.time() - start),
                "calls_seen": [f"{r['endpoint']} {r['status']}" for r in requests]}

    @tool
    async def set_options(self, ctx, stock_threshold: int | None = None, listings_display_limit: int | None = None,
                          transactions_display_limit: int | None = None):
        """Change the entry's options through its options flow (this reloads the entry) and refresh Home Assistant. Unset values keep their current setting.

        Args:
            stock_threshold: low-stock threshold, 0 to 20 (default 5)
            listings_display_limit: listings shown in attributes, 1 to 25 (default 5)
            transactions_display_limit: transactions shown in attributes, 1 to 25 (default 10)
        """
        entry = (await ctx.ha.rest("GET", f"/api/config/config_entries/entry?domain={self.config.domain}"))[0]
        flow = await ctx.ha.rest("POST", "/api/config/config_entries/options/flow", {"handler": entry["entry_id"]})
        answers = {k: v for k, v in {"stock_threshold": stock_threshold, "listings_display_limit": listings_display_limit,
                                     "transactions_display_limit": transactions_display_limit}.items() if v is not None}
        for field in flow.get("data_schema", []):
            if field["name"] not in answers and "default" in field:
                answers[field["name"]] = field["default"]
        result = await ctx.ha.rest("POST", f"/api/config/config_entries/options/flow/{flow['flow_id']}", answers)
        if result.get("type") != "create_entry":
            raise RuntimeError(f"options flow refused {answers}: {result.get('errors')}")
        await asyncio.sleep(3)  # the update listener reloads the entry
        await ctx.refresh()
        return {"options": result.get("data") or answers}

    @tool
    async def create_trigger_automation(self, ctx, trigger_type: str):
        """Create (or replace) an automation that uses the shop device's trigger and, when it runs, fires an etsyapp_qa_automation_ran event carrying the trigger type and the trigger's event data. Check it with capture_events.

        Args:
            trigger_type: new_order, new_review or low_stock
        """
        if trigger_type not in ("new_order", "new_review", "low_stock"):
            raise ValueError("trigger_type must be new_order, new_review or low_stock")
        device_id = await self._device_id(ctx)
        triggers = await ctx.ha.ws("device_automation/trigger/list", device_id=device_id)
        if not any(t.get("type") == trigger_type for t in triggers):
            raise RuntimeError(f"the device offers no {trigger_type} trigger: {triggers}")
        automation_id = f"etsy_qa_{trigger_type}"
        config = {
            "id": automation_id, "alias": f"Etsy QA {trigger_type}", "mode": "queued",
            "triggers": [{"trigger": "device", "device_id": device_id, "domain": "etsyapp", "type": trigger_type}],
            "actions": [{"event": QA_EVENT, "event_data": {
                "trigger_type": trigger_type, "event_data": "{{ trigger.event.data }}"}}],
        }
        await ctx.ha.rest("POST", f"/api/config/automation/config/{automation_id}", config)
        await asyncio.sleep(2)
        states = await ctx.ha.rest("GET", "/api/states")
        entity = next((s for s in states if s["entity_id"].startswith("automation.")
                       and s["attributes"].get("id") == automation_id), None)
        if entity is None:
            raise RuntimeError("automation was saved but did not load; read_log may say why")
        return {"automation": entity["entity_id"], "state": entity["state"], "device_id": device_id}

    async def _device_id(self, ctx) -> str:
        entries = await ctx.ha.rest("GET", f"/api/config/config_entries/entry?domain={self.config.domain}")
        entry_ids = {e["entry_id"] for e in entries}
        devices = await ctx.ha.ws("config/device_registry/list")
        for device in devices:
            if any(i[0] == "etsyapp" and i[1] in entry_ids for i in device.get("identifiers", [])):
                return device["id"]
        raise RuntimeError("no Etsy shop device found")

    # Checks

    @check
    async def sensors_available(self, ctx):
        """No Etsy sensor is unavailable at the end of the run."""
        bad = [s["entity_id"] for s in await ctx.sensors() if s["state"] in ("unavailable", "unknown")]
        assert not bad, f"unavailable or unknown: {', '.join(bad)}"

    @check
    async def requests_signed(self, ctx):
        """Every request the integration sent to the bridge carried the API key and a valid HMAC signature."""
        bad = [r for r in await ctx.fetch("GET", f"{ctx.url('fake')}/_admin/requests")
               if r["auth"] not in ("ok",)]
        assert not bad, "refused requests: " + "; ".join(
            f"{r['method']} {r['path']} -> {r['status']} ({r['auth']})" for r in bad[:5])

    @check
    async def failures_cleared(self, ctx):
        """The run left no forced failure set on the fake bridge."""
        fail = (await self._data(ctx))["fail"]
        return f"still failing: {fail}" if fail else None


def _epoch(iso: str) -> float:
    from datetime import datetime

    return datetime.fromisoformat(iso).timestamp()
