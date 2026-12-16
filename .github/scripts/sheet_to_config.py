#!/usr/bin/env python3
"""スプレッドシート（ウェブに公開した CSV）のお知らせを app-config.json の notices に書き直す。

使い方: python3 sheet_to_config.py お知らせ.csv app-config.json app-config-test.json
- minimumVersion・latestVersion など notices 以外は、今の app-config.json のまま残す。
- 「試し」が TRUE の行は app-config-test.json にだけ入れる（開発版と TestFlight だけが読む。notice3）。
  app-config-test.json は app-config.json と同じ中身に、試しの行を足したもの。
- id か日本語の見出しに「試し」「テスト」「test」が入っているのに「試し」が TRUE でない行は、本番に出さないよう止める。
- 1行でもおかしければ何も書かずに止まる（終了コード 1）。理由は標準出力に出す。
- 中身が変わらなければファイルを書かない。
書き方は .github/NOTICES.md。
"""
import csv
import io
import json
import re
import sys
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))

# スプレッドシートの見出し（1行目）と、JSON の項目の対応。並びは問わない。
COLUMNS = {
    "公開": "publish",
    "id": "id",
    "日付": "date",
    "開始": "start",
    "終了": "end",
    "対象の版（から）": "minVersion",
    "対象の版（まで）": "maxVersion",
    "起動時に出す": "popup",
    "日本語の見出し": "ja_title",
    "日本語の本文": "ja_body",
    "英語の見出し": "en_title",
    "英語の本文": "en_body",
    "韓国語の見出し": "ko_title",
    "韓国語の本文": "ko_body",
    "リンク": "link",
    "試し": "test",
}
REQUIRED_HEADERS = {"公開", "id", "日付", "日本語の見出し", "日本語の本文", "英語の見出し", "英語の本文"}
TRUE_WORDS = {"true", "1", "yes", "はい", "○", "◯", "✓", "✔"}
FALSE_WORDS = {"false", "0", "no", "いいえ", "", "×"}
# 試しらしい行の目印（「試し」の列を付け忘れたまま本番に出さないため）
TEST_LIKE = re.compile(r"試し|テスト|test", re.IGNORECASE)
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
VERSION_PATTERN = re.compile(r"^\d+(\.\d+){0,2}$")
DATE_PATTERN = re.compile(
    r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?$"
)


class RowError(Exception):
    pass


def norm(text):
    # 全角の数字や記号を半角にそろえ、前後の空白を取る（id・版・日付・リンク用）
    return text.strip().translate(str.maketrans(
        "０１２３４５６７８９．／：－　", "0123456789./:- "))


def parse_bool(raw, name, default):
    value = norm(raw).lower()
    if value == "":
        return default
    if value in TRUE_WORDS:
        return True
    if value in FALSE_WORDS:
        return False
    raise RowError(f"{name} は TRUE か FALSE（チェックボックス）にしてください: 「{raw}」")


def parse_date(raw, name):
    value = norm(raw)
    if value == "":
        return None
    match = DATE_PATTERN.match(value)
    if not match:
        raise RowError(f"{name} の書き方が読めません: 「{raw}」（例 2026/12/20 または 2026/12/20 9:00）")
    y, mo, d, h, mi, s = (int(g) if g else 0 for g in match.groups())
    try:
        return datetime(y, mo, d, h, mi, s, tzinfo=JST)
    except ValueError:
        raise RowError(f"{name} がありえない日時です: 「{raw}」")


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%S+09:00")


def parse_version(raw, name):
    value = norm(raw)
    if value == "":
        return None
    if not VERSION_PATTERN.match(value):
        raise RowError(f"{name} は 1.2 のような版の番号にしてください: 「{raw}」")
    return value


def text(raw):
    # 本文の改行はそのまま。行末の空白と、前後の空行だけ取る
    lines = [line.rstrip() for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip()


def version_key(version):
    return [int(part) for part in version.split(".")] + [0] * (3 - version.count(".") - 1)


def convert_row(row):
    notice_id = norm(row.get("id", ""))
    if not ID_PATTERN.match(notice_id):
        raise RowError(f"id は半角の英数字と - _ . で64字までにしてください: 「{row.get('id', '')}」")

    date = parse_date(row.get("date", ""), "日付")
    start = parse_date(row.get("start", ""), "開始")
    end = parse_date(row.get("end", ""), "終了")
    if date is None:
        raise RowError("日付が空です")
    if start and end and start >= end:
        raise RowError("終了が開始より前か同じです")

    min_version = parse_version(row.get("minVersion", ""), "対象の版（から）")
    max_version = parse_version(row.get("maxVersion", ""), "対象の版（まで）")
    if min_version and max_version and version_key(min_version) > version_key(max_version):
        raise RowError("対象の版（から）が（まで）より新しくなっています")

    notice = {"id": notice_id, "date": iso(date)}
    if start:
        notice["start"] = iso(start)
    if end:
        notice["end"] = iso(end)
    if min_version:
        notice["minVersion"] = min_version
    if max_version:
        notice["maxVersion"] = max_version
    notice["popup"] = parse_bool(row.get("popup", ""), "起動時に出す", True)

    for lang, label, required in (("ja", "日本語", True), ("en", "英語", True), ("ko", "韓国語", False)):
        title = text(row.get(f"{lang}_title", ""))
        body = text(row.get(f"{lang}_body", ""))
        if not title and not body and not required:
            continue
        if not title or not body:
            raise RowError(f"{label}の見出しと本文は両方とも書いてください")
        notice[lang] = {"title": title, "body": body}

    link = norm(row.get("link", ""))
    if link.lower() == "contact":
        # アプリの中のお問い合わせ（メールの画面）を開くボタンを出す。1.2 から
        notice["link"] = "contact"
    elif link:
        if not re.match(r"^https://[^\s]+$", link):
            raise RowError(f"リンクは https:// で始まる1つの URL か contact にしてください: 「{row.get('link', '')}」")
        notice["link"] = link
    return notice


def convert(csv_text):
    if csv_text.lstrip().lower().startswith(("<!doctype", "<html")):
        raise SystemExit("CSV でなくウェブページが返ってきました。スプレッドシートの「ウェブに公開」が切れていないか確かめてください。")
    reader = csv.reader(io.StringIO(csv_text.lstrip("﻿")))
    rows = list(reader)
    if not rows:
        raise SystemExit("スプレッドシートが空です（見出しの行もありません）。")
    headers = [h.strip() for h in rows[0]]
    missing = sorted(REQUIRED_HEADERS - set(headers))
    if missing:
        raise SystemExit("見出しの行に次の列がありません: " + "、".join(missing))
    unknown = [h for h in headers if h and h not in COLUMNS]
    if unknown:
        raise SystemExit("知らない列があります（見出しの書き間違い？）: " + "、".join(unknown))

    notices, errors, seen = [], [], {}
    for line_no, cells in enumerate(rows[1:], start=2):
        row = {COLUMNS[h]: (cells[i] if i < len(cells) else "") for i, h in enumerate(headers) if h}
        if not any(value.strip() for value in row.values()):
            continue
        try:
            if not parse_bool(row.get("publish", ""), "公開", False):
                continue
            notice = convert_row(row)
            is_test = parse_bool(row.get("test", ""), "試し", False)
            if not is_test and (TEST_LIKE.search(notice["id"]) or TEST_LIKE.search(notice["ja"]["title"])):
                raise RowError("試しのお知らせに見えます。本番に出してよいなら id と見出しから「試し」「テスト」「test」を外し、"
                               "開発版と TestFlight だけに出すなら「試し」にチェックを入れてください")
            if notice["id"] in seen:
                raise RowError(f"id「{notice['id']}」が {seen[notice['id']]} 行目と同じです")
            seen[notice["id"]] = line_no
            notices.append((notice, is_test))
        except RowError as error:
            errors.append(f"{line_no} 行目: {error}")
    if errors:
        raise SystemExit("スプレッドシートに直すところがあります。app-config.json は前のままです。\n" + "\n".join(errors))
    notices.sort(key=lambda pair: (pair[0]["date"], pair[0]["id"]), reverse=True)
    return notices


def write_if_changed(path, config):
    new_text = json.dumps(config, ensure_ascii=False, indent=2) + "\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == new_text:
                return False
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_text)
    return True


def main():
    csv_path, config_path, test_path = sys.argv[1], sys.argv[2], sys.argv[3]
    with open(csv_path, encoding="utf-8") as f:
        pairs = convert(f.read())
    with open(config_path, encoding="utf-8") as f:
        config = json.load(f)
    # 本番（App Store の版が読む）には試しの行を入れない
    production = [notice for notice, is_test in pairs if not is_test]
    everything = [notice for notice, _ in pairs]
    config["notices"] = production
    test_config = dict(config, notices=everything)
    changed = write_if_changed(config_path, config)
    test_changed = write_if_changed(test_path, test_config)
    tests = [notice["id"] for notice, is_test in pairs if is_test]
    summary = (f"本番 {len(production)} 件: " + ("、".join(n["id"] for n in production) or "なし")
               + f" ／ 試しだけ {len(tests)} 件: " + ("、".join(tests) or "なし"))
    if not changed and not test_changed:
        print("変わりなし（" + summary + "）")
        return
    print("書き直しました（" + summary + "）")


if __name__ == "__main__":
    main()
