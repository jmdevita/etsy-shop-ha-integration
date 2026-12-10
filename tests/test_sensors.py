"""Test Etsy sensor entities."""

import pytest
import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch
from pathlib import Path
from custom_components.etsyapp.sensor import (
    EtsyShopInfo,
    EtsyActiveListings,
    EtsyRecentOrders,
    EtsyLastOrder,
    EtsyPendingOrders,
    EtsyShopStats,
)
from custom_components.etsyapp.coordinator import EtsyUpdateCoordinator


# Load the fixture data
fixtures_path = Path(__file__).parent / "fixtures"
with open(fixtures_path / "etsy_shop_data.json") as file:
    etsy_data = json.load(file)

with open(fixtures_path / "etsy_empty_data.json") as file:
    empty_data = json.load(file)

with open(fixtures_path / "etsy_receipts_data.json") as file:
    receipts_fixture = json.load(file)


def _receipts_coordinator_data():
    """Build a coordinator data dict matching the post-swap shape.

    Mirrors what coordinator._fetch_direct now produces: receipts + a
    flattened transactions list + last_payment.
    """
    receipts = receipts_fixture["receipts"]
    transactions = []
    for r in receipts:
        transactions.extend(r.get("transactions") or [])
    return {
        "shop": receipts_fixture["shop"],
        "listings": receipts_fixture["listings"],
        "transactions": transactions,
        "receipts": receipts,
        "last_payment": receipts_fixture["last_payment"],
        "listings_count": len(receipts_fixture["listings"]),
        "transactions_count": len(transactions),
        "last_updated": "2025-01-01 00:00:00.000000",
    }


@pytest.mark.asyncio
async def test_etsy_shop_info_sensor():
    """Test the EtsyShopInfo sensor with valid data."""
    # Mock the coordinator
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyShopInfo(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == "TestEtsyShop"
    assert sensor.extra_state_attributes["shop_id"] == "56636211"  # Should be string without commas
    assert sensor.extra_state_attributes["shop_name"] == "TestEtsyShop"
    assert sensor.extra_state_attributes["currency_code"] == "USD"
    assert sensor.extra_state_attributes["title"] == "Handmade Crafts & Accessories"
    assert sensor.extra_state_attributes["transaction_sold_count"] == 1500
    assert sensor.extra_state_attributes["listing_active_count"] == 2
    assert sensor.extra_state_attributes["review_average"] == 4.8
    assert sensor.extra_state_attributes["review_count"] == 125
    assert sensor.extra_state_attributes["shop_url"] == "https://www.etsy.com/shop/TestEtsyShop"
    # Check that creation_date is formatted (not just a timestamp number)
    assert "2009-02-13" in sensor.extra_state_attributes["creation_date"]  # Date should be formatted
    assert ":" in sensor.extra_state_attributes["creation_date"]  # Should have time component


@pytest.mark.asyncio
async def test_etsy_shop_info_sensor_no_data():
    """Test the EtsyShopInfo sensor when no data is available."""
    # Mock the coordinator with no data
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = None
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyShopInfo(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == "No shop data"
    assert sensor._attr_icon == "mdi:store-off"


@pytest.mark.asyncio
async def test_etsy_active_listings_sensor():
    """Test the EtsyActiveListings sensor with valid data."""
    # Mock the coordinator
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyActiveListings(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == 2  # listings_count
    assert sensor.extra_state_attributes["listings_count"] == 2
    assert len(sensor.extra_state_attributes["recent_listings"]) == 2
    assert sensor.extra_state_attributes["total_views"] == 430  # 250 + 180
    assert sensor.extra_state_attributes["total_favorites"] == 20  # 12 + 8
    assert sensor._attr_icon == "mdi:numeric-2-circle"


@pytest.mark.asyncio
async def test_etsy_active_listings_sensor_empty():
    """Test the EtsyActiveListings sensor with no listings."""
    # Mock the coordinator with empty data
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = empty_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyActiveListings(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == 0
    assert sensor._attr_icon == "mdi:format-list-bulleted-off"
    assert "active_listings" in sensor.extra_state_attributes or "recent_listings" in sensor.extra_state_attributes


@pytest.mark.asyncio
async def test_etsy_recent_orders_sensor():
    """Test the EtsyRecentOrders sensor with valid data."""
    # Mock the coordinator
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyRecentOrders(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == 3  # transactions_count
    assert sensor.extra_state_attributes["transactions_count"] == 3
    assert len(sensor.extra_state_attributes["recent_transactions"]) == 3
    assert sensor.extra_state_attributes["total_recent_revenue"] == 94.0  # 25.00*1 + 12.00*2 + 45.00*1
    assert sensor.extra_state_attributes["currency_code"] == "USD"
    assert sensor._attr_icon == "mdi:numeric-3-circle"
    
    # Check that transaction IDs and dates are properly formatted
    first_transaction = sensor.extra_state_attributes["recent_transactions"][0]
    assert first_transaction["transaction_id"] == "111111111"  # Should be string
    assert first_transaction["listing_id"] == "123456789"  # Should be string
    assert first_transaction["buyer_user_id"] == "22222222"  # Should be string
    # Check that dates are formatted (not just timestamp numbers)
    assert "2023-09-04" in first_transaction["created_date"]  # Date should be formatted
    assert ":" in first_transaction["created_date"]  # Should have time component
    assert "2023-09-04" in first_transaction["updated_date"]  # Date should be formatted
    assert ":" in first_transaction["updated_date"]  # Should have time component


@pytest.mark.asyncio
async def test_etsy_recent_orders_sensor_empty():
    """Test the EtsyRecentOrders sensor with no transactions."""
    # Mock the coordinator with empty data
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = empty_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyRecentOrders(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == 0
    assert sensor._attr_icon == "mdi:shopping-off"
    assert sensor.extra_state_attributes["recent_transactions"] == []


@pytest.mark.asyncio
async def test_etsy_last_order_sensor():
    """Test the EtsyLastOrder sensor groups transactions by receipt_id."""
    # Mock the coordinator
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyLastOrder(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # The most recent order is receipt_id 5550001 (timestamp 1693843200)
    # It has 2 transactions: Wallet (qty 1, $25) + Keychain (qty 2, $12)
    assert sensor.state == 3  # total quantity: 1 + 2
    assert sensor.extra_state_attributes["receipt_id"] == "5550001"
    assert sensor.extra_state_attributes["buyer_user_id"] == "22222222"
    assert sensor.extra_state_attributes["item_count"] == 2  # 2 distinct SKUs
    assert sensor.extra_state_attributes["order_total"] == 49.0  # 25 + (12 * 2)
    assert sensor.extra_state_attributes["currency_code"] == "USD"
    assert len(sensor.extra_state_attributes["items"]) == 2
    assert sensor._attr_icon == "mdi:cart"

    # Verify item details
    items = sensor.extra_state_attributes["items"]
    titles = [item["title"] for item in items]
    assert "Handmade Leather Wallet" in titles
    assert "Matching Leather Keychain" in titles
    skus = {item["title"]: item["sku"] for item in items}
    assert skus["Handmade Leather Wallet"] == "WALLET-BRN-01"
    assert skus["Matching Leather Keychain"] == ""


@pytest.mark.asyncio
async def test_etsy_last_order_sensor_with_receipts():
    """EtsyLastOrder pulls buyer name + totals from receipts when present."""
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = _receipts_coordinator_data()
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    sensor = EtsyLastOrder(mock_coordinator)
    sensor.async_write_ha_state = Mock()
    sensor._handle_coordinator_update()

    attrs = sensor.extra_state_attributes

    # Legacy keys preserved (backward compatibility for existing dashboards)
    assert attrs["receipt_id"] == "5550001"
    assert attrs["buyer_user_id"] == "22222222"
    assert attrs["order_total"] == 49.0  # items-only subtotal — UNCHANGED meaning
    assert attrs["currency_code"] == "USD"
    assert attrs["item_count"] == 2
    assert len(attrs["items"]) == 2

    # New receipt-level fields
    assert attrs["buyer_name"] == "Jane Doe"
    assert attrs["subtotal"] == 49.0
    assert attrs["grandtotal"] == 55.0
    assert attrs["total_shipping_cost"] == 5.0
    assert attrs["total_tax_cost"] == 1.0
    assert attrs["message_from_buyer"] == "Please ship soon!"
    assert attrs["status"] == "Paid"
    assert attrs["is_paid"] is True
    assert attrs["is_shipped"] is False

    # Payment-derived figures (the issue's primary ask)
    assert attrs["amount_gross"] == 55.0
    assert attrs["amount_fees"] == 8.25
    assert attrs["amount_net"] == 46.75


@pytest.mark.asyncio
async def test_etsy_last_order_legacy_fallback():
    """Legacy fallback path: no receipts key, just transactions (proxy skew)."""
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    # etsy_data has transactions but no receipts/last_payment — mimics an
    # older proxy that hasn't been upgraded yet.
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    sensor = EtsyLastOrder(mock_coordinator)
    sensor.async_write_ha_state = Mock()
    sensor._handle_coordinator_update()

    attrs = sensor.extra_state_attributes

    # Legacy attrs still work — synthesizes a receipt from grouped transactions
    assert sensor.state == 3
    assert attrs["receipt_id"] == "5550001"
    assert attrs["buyer_user_id"] == "22222222"
    assert attrs["order_total"] == 49.0
    assert attrs["item_count"] == 2
    assert attrs["currency_code"] == "USD"

    # New receipt-level fields absent (no source data to populate them)
    assert "buyer_name" not in attrs
    assert "grandtotal" not in attrs
    assert "amount_net" not in attrs


@pytest.mark.asyncio
async def test_etsy_last_order_sensor_empty():
    """Test the EtsyLastOrder sensor with no transactions."""
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = empty_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    sensor = EtsyLastOrder(mock_coordinator)
    sensor.async_write_ha_state = Mock()

    sensor._handle_coordinator_update()

    assert sensor.state == 0
    assert sensor._attr_icon == "mdi:cart-off"
    assert sensor.extra_state_attributes == {}


@pytest.mark.asyncio
async def test_etsy_shop_stats_sensor():
    """Test the EtsyShopStats sensor with valid data."""
    # Mock the coordinator
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = etsy_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyShopStats(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state includes "total sales" text and correct count
    assert sensor.state == "1500 total sales"
    assert sensor.extra_state_attributes["total_sales"] == 1500
    assert sensor.extra_state_attributes["active_listings"] == 2
    assert sensor.extra_state_attributes["recent_transactions"] == 3
    assert sensor.extra_state_attributes["total_views"] == 430
    assert sensor.extra_state_attributes["total_favorites"] == 20
    assert sensor.extra_state_attributes["recent_revenue"] == 94.0
    assert sensor.extra_state_attributes["shop_currency"] == "USD"
    assert sensor.extra_state_attributes["average_rating"] == 4.8
    assert sensor.extra_state_attributes["total_reviews"] == 125


@pytest.mark.asyncio
async def test_etsy_shop_stats_sensor_no_data():
    """Test the EtsyShopStats sensor when no data is available."""
    # Mock the coordinator with no data
    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = None
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Initialize the sensor
    sensor = EtsyShopStats(mock_coordinator)
    sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance

    # Trigger coordinator update handler
    sensor._handle_coordinator_update()

    # Assert the state and attributes
    assert sensor.state == "No data"
    assert sensor._attr_icon == "mdi:chart-line-off"


@pytest.mark.asyncio 
async def test_all_sensors_with_partial_data():
    """Test all sensors handle partial/missing data gracefully."""
    # Create data with missing shop info
    partial_data = {
        "shop": {},
        "listings": etsy_data["listings"][:1],  # Only one listing
        "transactions": [],  # No transactions
        "listings_count": 1,
        "transactions_count": 0,
        "last_updated": etsy_data["last_updated"]
    }

    mock_coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    mock_coordinator.data = partial_data
    mock_coordinator.config_entry = AsyncMock()
    mock_coordinator.config_entry.entry_id = "test_entry_id"
    mock_coordinator.config_entry.options = {}

    # Test all sensors
    sensors = [
        EtsyShopInfo(mock_coordinator),
        EtsyActiveListings(mock_coordinator),
        EtsyRecentOrders(mock_coordinator),
        EtsyLastOrder(mock_coordinator),
        EtsyShopStats(mock_coordinator),
    ]

    for sensor in sensors:
        sensor.async_write_ha_state = Mock()  # Mock to avoid requiring hass instance
        sensor._handle_coordinator_update()
        # All should complete without errors
        assert sensor.state is not None

ALL_SENSORS = [EtsyShopInfo, EtsyActiveListings, EtsyRecentOrders, EtsyLastOrder, EtsyPendingOrders, EtsyShopStats]


def _coordinator(data):
    coordinator = AsyncMock(spec=EtsyUpdateCoordinator)
    coordinator.data = data
    coordinator.config_entry = AsyncMock()
    coordinator.config_entry.entry_id = "test_entry_id"
    coordinator.config_entry.options = {}
    return coordinator


@pytest.mark.asyncio
@pytest.mark.parametrize("sensor_class", ALL_SENSORS)
async def test_sensor_shows_existing_data_when_added(sensor_class):
    """A sensor added after the coordinator already has data (e.g. after an
    entry reload) shows that data right away instead of staying unknown."""
    sensor = sensor_class(_coordinator(_receipts_coordinator_data()))
    sensor.async_write_ha_state = Mock()

    with patch("homeassistant.helpers.update_coordinator.CoordinatorEntity.async_added_to_hass", AsyncMock()):
        await sensor.async_added_to_hass()

    assert sensor.state is not None
    sensor.async_write_ha_state.assert_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("sensor_class", ALL_SENSORS)
async def test_sensor_waits_when_added_without_data(sensor_class):
    """Without coordinator data, adding the sensor writes nothing."""
    sensor = sensor_class(_coordinator(None))
    sensor.async_write_ha_state = Mock()

    with patch("homeassistant.helpers.update_coordinator.CoordinatorEntity.async_added_to_hass", AsyncMock()):
        await sensor.async_added_to_hass()

    sensor.async_write_ha_state.assert_not_called()
