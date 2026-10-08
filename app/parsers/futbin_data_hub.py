"""Deterministic parsers for FUTBIN FC27 Data Hub browser captures."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models.data_hub import (
    DataHubFodderPoint,
    DataHubFodderRelease,
    DataHubFodderSnapshot,
    DataHubPricePremiumEstimate,
    DataHubPricePremiumRecord,
    DataHubPricePremiumSnapshot,
    DataHubValuePickGroup,
    DataHubValuePickList,
    DataHubValuePickRecord,
    DataHubValuePickSnapshot,
)
from app.parsers._data_hub import (
    extract_canonical_url,
    extract_page_json,
    parse_required_coin,
    parse_source_timestamp,
    require_bool,
    require_list,
    require_mapping,
    require_number,
    require_platform_mapping,
    require_positive_number,
    require_text,
)
from app.parsers._futbin_values import FutbinHtmlParseError
from app.parsers._quality import ParseReport, RowRejection, make_parse_report

SOURCE = "futbin"


def _value_pick_record(raw: object, *, row_number: int) -> DataHubValuePickRecord:
    data = require_mapping(raw, f"value-pick row {row_number}")
    return DataHubValuePickRecord(
        card_id=require_text(data.get("key"), "value-pick key"),
        name=require_text(data.get("name"), "value-pick name"),
        version_name=require_text(data.get("versionName"), "value-pick versionName"),
        category=require_text(data.get("category"), "value-pick category"),
        actual_price=parse_required_coin(data.get("actualText"), "value-pick actualText"),
        actual_text=require_text(data.get("actualText"), "value-pick actualText"),
        expected_price=parse_required_coin(data.get("expectedText"), "value-pick expectedText"),
        expected_text=require_text(data.get("expectedText"), "value-pick expectedText"),
        percent=require_number(data.get("percent"), "value-pick percent"),
        percent_text=require_text(data.get("percentText"), "value-pick percentText"),
        coins=require_number(data.get("coins"), "value-pick coins"),
        coins_text=require_text(data.get("coinsText"), "value-pick coinsText"),
        marker_radius=require_positive_number(data.get("markerRadius"), "value-pick markerRadius"),
    )


def parse_value_picks(
    html: str,
    *,
    captured_at: datetime,
) -> ParseReport[DataHubValuePickSnapshot]:
    page = extract_page_json(html)
    groups_by_platform = require_platform_mapping(page.get("groupsByPlatform"), "groupsByPlatform")
    source_url = extract_canonical_url(html)
    snapshots: list[DataHubValuePickSnapshot] = []
    rejections: list[RowRejection] = []
    total_rows = 0
    row_number = 0

    for platform in ("pc", "ps"):
        groups = require_list(groups_by_platform[platform], f"groupsByPlatform.{platform}")
        parsed_groups: list[DataHubValuePickGroup] = []
        for group_index, raw_group in enumerate(groups, start=1):
            group = require_mapping(raw_group, f"{platform} group {group_index}")
            group_key = require_text(group.get("key"), f"{platform} group key")
            label = require_text(group.get("label"), f"{platform} group label")
            card_count_text = require_text(group.get("cardCountText"), f"{platform} cardCountText")
            raw_lists = require_list(group.get("lists"), f"{platform} group {group_key} lists")
            parsed_lists: list[DataHubValuePickList] = []
            seen: dict[tuple[str, str, str], DataHubValuePickRecord] = {}
            for list_index, raw_list in enumerate(raw_lists, start=1):
                list_data = require_mapping(raw_list, f"{platform} {group_key} list {list_index}")
                score = require_text(list_data.get("score"), "value-pick score")
                view = require_text(list_data.get("view"), "value-pick view")
                cards = require_list(list_data.get("cards"), f"{platform} {group_key} {score}/{view} cards")
                accepted_cards: list[DataHubValuePickRecord] = []
                for raw_card in cards:
                    row_number += 1
                    total_rows += 1
                    try:
                        card = _value_pick_record(raw_card, row_number=row_number)
                        identity = (group_key, score, view, card.card_id)
                        previous = seen.get(identity)
                        if previous is not None:
                            reason = (
                                f"Conflicting duplicate value-pick record: {identity}"
                                if previous != card
                                else f"Duplicate value-pick record: {identity}"
                            )
                            raise FutbinHtmlParseError(reason)
                        seen[identity] = card
                        accepted_cards.append(card)
                    except FutbinHtmlParseError as exc:
                        rejections.append(RowRejection(row_number=row_number, reason=str(exc)))
                parsed_lists.append(DataHubValuePickList(score=score, view=view, records=tuple(accepted_cards)))
            parsed_groups.append(
                DataHubValuePickGroup(
                    key=group_key,
                    label=label,
                    card_count_text=card_count_text,
                    lists=tuple(parsed_lists),
                )
            )
        snapshots.append(
            DataHubValuePickSnapshot(
                platform=platform,
                source=SOURCE,
                source_url=source_url,
                captured_at=captured_at,
                groups=tuple(parsed_groups),
            )
        )

    return make_parse_report(snapshots, total_rows=total_rows, rejections=rejections)


def _premium_estimate(raw: object, *, prefix: str) -> DataHubPricePremiumEstimate:
    data = require_mapping(raw, prefix)
    return DataHubPricePremiumEstimate(
        percent=require_number(data.get("percent"), f"{prefix}.percent"),
        percent_text=require_text(data.get("percentText"), f"{prefix}.percentText"),
        coins=require_number(data.get("coins"), f"{prefix}.coins"),
        coins_text=require_text(data.get("coinsText"), f"{prefix}.coinsText"),
        coins_with_unit_text=require_text(data.get("coinsWithUnitText"), f"{prefix}.coinsWithUnitText"),
        geometric_means_text=require_text(data.get("geometricMeansText"), f"{prefix}.geometricMeansText"),
        cards_used_text=require_text(data.get("cardsUsedText"), f"{prefix}.cardsUsedText"),
        uncertain=require_bool(data.get("uncertain"), f"{prefix}.uncertain"),
        range_text=require_text(data.get("rangeText"), f"{prefix}.rangeText"),
    )


def _premium_record(raw_category: object, *, variant: str, platform: str, row_number: int) -> DataHubPricePremiumRecord:
    category = require_mapping(raw_category, f"{platform} category {row_number}")
    block = category.get(variant)
    if block is None:
        raise FutbinHtmlParseError(f"{platform} category {row_number} {variant} block is missing")
    data = require_mapping(block, f"{platform} category {row_number} {variant}")
    unsupported = data.get("unsupportedNoteByMethod") or {}
    no_estimate = data.get("noEstimateNoteByMethod") or {}
    unsupported_map = require_mapping(unsupported, f"{platform} {variant} unsupportedNoteByMethod")
    no_estimate_map = require_mapping(no_estimate, f"{platform} {variant} noEstimateNoteByMethod")
    raw_estimate = data.get("raw")
    adjusted_estimate = data.get("adjusted")
    if raw_estimate is None and "raw" not in unsupported_map and "raw" not in no_estimate_map:
        raise FutbinHtmlParseError(f"{platform} {variant} raw estimate missing without a reason")
    if adjusted_estimate is None and "adjusted" not in unsupported_map and "adjusted" not in no_estimate_map:
        raise FutbinHtmlParseError(f"{platform} {variant} adjusted estimate missing without a reason")
    label = require_text(category.get("label"), f"{platform} category label")
    series_label = require_text(data.get("label"), f"{platform} {variant} label")
    return DataHubPricePremiumRecord(
        category_key=require_text(category.get("key"), f"{platform} category key"),
        label=label,
        variant=variant,  # type: ignore[arg-type]
        series_label=series_label,
        is_goalkeeper=require_bool(category.get("isGoalkeeper"), f"{platform} isGoalkeeper"),
        raw=_premium_estimate(raw_estimate, prefix=f"{platform} {variant} raw") if raw_estimate is not None else None,
        adjusted=_premium_estimate(adjusted_estimate, prefix=f"{platform} {variant} adjusted") if adjusted_estimate is not None else None,
        unsupported_notes={str(key): require_text(value, f"unsupported note {key}") for key, value in unsupported_map.items()},
        no_estimate_notes={str(key): require_text(value, f"no-estimate note {key}") for key, value in no_estimate_map.items()},
    )


def parse_price_premium(
    html: str,
    *,
    captured_at: datetime,
) -> ParseReport[DataHubPricePremiumSnapshot]:
    page = extract_page_json(html)
    categories_by_platform = require_platform_mapping(page.get("categoriesByPlatform"), "categoriesByPlatform")
    source_url = extract_canonical_url(html)
    snapshots: list[DataHubPricePremiumSnapshot] = []
    rejections: list[RowRejection] = []
    total_rows = 0
    row_number = 0
    for platform in ("pc", "ps"):
        categories = require_list(categories_by_platform[platform], f"categoriesByPlatform.{platform}")
        records: list[DataHubPricePremiumRecord] = []
        seen: dict[tuple[str, str], DataHubPricePremiumRecord] = {}
        for category_index, category in enumerate(categories, start=1):
            for variant in ("base", "plus"):
                row_number += 1
                total_rows += 1
                try:
                    record = _premium_record(category, variant=variant, platform=platform, row_number=category_index)
                    identity = (record.category_key, record.variant)
                    previous = seen.get(identity)
                    if previous is not None:
                        reason = (
                            f"Conflicting duplicate price-premium record: {(platform, *identity)}"
                            if previous != record
                            else f"Duplicate price-premium record: {(platform, *identity)}"
                        )
                        raise FutbinHtmlParseError(reason)
                    seen[identity] = record
                    records.append(record)
                except FutbinHtmlParseError as exc:
                    rejections.append(RowRejection(row_number=row_number, reason=str(exc)))
        snapshots.append(
            DataHubPricePremiumSnapshot(
                platform=platform,
                dimension="playstyles",
                source=SOURCE,
                source_url=source_url,
                captured_at=captured_at,
                records=tuple(records),
            )
        )
    return make_parse_report(snapshots, total_rows=total_rows, rejections=rejections)


def parse_fodder_prices(
    html: str,
    *,
    captured_at: datetime,
) -> ParseReport[DataHubFodderSnapshot]:
    page = extract_page_json(html)
    ratings_by_platform = require_platform_mapping(page.get("ratingsByPlatform"), "ratingsByPlatform")
    source_url = extract_canonical_url(html)
    snapshots: list[DataHubFodderSnapshot] = []
    rejections: list[RowRejection] = []
    total_rows = 0
    row_number = 0
    for platform in ("pc", "ps"):
        ratings = require_list(ratings_by_platform[platform], f"ratingsByPlatform.{platform}")
        for rating_index, raw_rating in enumerate(ratings, start=1):
            rating_data = require_mapping(raw_rating, f"{platform} rating {rating_index}")
            rating_raw = rating_data.get("rating")
            if isinstance(rating_raw, bool) or not isinstance(rating_raw, int):
                raise FutbinHtmlParseError(f"{platform} rating must be an integer")
            if not 1 <= rating_raw <= 99:
                raise FutbinHtmlParseError(f"{platform} rating must be between 1 and 99")
            label = require_text(rating_data.get("label"), f"{platform} rating label")
            main = require_bool(rating_data.get("main"), f"{platform} rating main")
            raw_points = require_list(rating_data.get("points"), f"{platform} rating {rating_raw} points")
            raw_releases = require_list(rating_data.get("releases"), f"{platform} rating {rating_raw} releases")
            points: list[DataHubFodderPoint] = []
            releases: list[DataHubFodderRelease] = []
            seen_points: dict[int, DataHubFodderPoint] = {}
            for raw_point in raw_points:
                row_number += 1
                total_rows += 1
                try:
                    point = require_mapping(raw_point, f"{platform} fodder point {row_number}")
                    source_point_at = parse_source_timestamp(point.get("x"), "fodder point timestamp", captured_at=captured_at)
                    fodder = require_positive_number(point.get("fodder"), "fodder")
                    cheapest = require_positive_number(point.get("cheapest"), "cheapest")
                    point_model = DataHubFodderPoint(
                        source_point_at=source_point_at,
                        source_date_text=require_text(point.get("xText"), "fodder xText"),
                        fodder=fodder,
                        fodder_text=require_text(point.get("fodderText"), "fodderText"),
                        cheapest=cheapest,
                        cheapest_text=require_text(point.get("cheapestText"), "cheapestText"),
                        card_count_text=require_text(point.get("cardCountText"), "cardCountText"),
                        thin=require_bool(point.get("thin"), "thin"),
                    )
                    key = int(source_point_at.timestamp() * 1000)
                    previous = seen_points.get(key)
                    if previous is not None:
                        reason = (
                            f"Conflicting duplicate fodder point: {(platform, rating_raw, key)}"
                            if previous != point_model
                            else f"Duplicate fodder point: {(platform, rating_raw, key)}"
                        )
                        raise FutbinHtmlParseError(reason)
                    seen_points[key] = point_model
                    points.append(point_model)
                except FutbinHtmlParseError as exc:
                    rejections.append(RowRejection(row_number=row_number, reason=str(exc)))
            seen_releases: set[tuple[int, str]] = set()
            for raw_release in raw_releases:
                row_number += 1
                total_rows += 1
                try:
                    release = require_mapping(raw_release, f"{platform} release {row_number}")
                    source_point_at = parse_source_timestamp(release.get("x"), "release timestamp", captured_at=captured_at)
                    source_date_text = require_text(release.get("xText"), "release xText")
                    text = require_text(release.get("text"), "release text")
                    identity = (int(source_point_at.timestamp() * 1000), text)
                    if identity in seen_releases:
                        raise FutbinHtmlParseError(f"Duplicate fodder release: {(platform, rating_raw, identity)}")
                    seen_releases.add(identity)
                    releases.append(
                        DataHubFodderRelease(
                            source_point_at=source_point_at,
                            source_date_text=source_date_text,
                            text=text,
                        )
                    )
                except FutbinHtmlParseError as exc:
                    rejections.append(RowRejection(row_number=row_number, reason=str(exc)))
            snapshots.append(
                DataHubFodderSnapshot(
                    platform=platform,
                    rating=rating_raw,
                    label=label,
                    main=main,
                    source=SOURCE,
                    source_url=source_url,
                    captured_at=captured_at,
                    points=tuple(points),
                    releases=tuple(releases),
                )
            )
    return make_parse_report(snapshots, total_rows=total_rows, rejections=rejections)
