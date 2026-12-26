import pathlib
import re

import pytest

import pyfltr.colloquial.check

_PatternList = list[tuple[re.Pattern[str], str | None]]


def _expand_pattern(pattern_str: str, *, pick: int = 0) -> str:
    literal, _, guard = pattern_str.partition("(?")
    if literal.isalpha() and guard.startswith(("!", "<!")):
        return literal
    s = re.sub(r"\(\?(?:<?[=!]|:)[^)]*\)", "", pattern_str)
    s = re.sub(r"\[([^\]]+)\]", lambda m: m.group(1)[pick % len(m.group(1))], s)
    s = re.sub(r"\(([^)]+)\)", lambda m: m.group(1).split("|")[0], s)
    s = s.replace(r"\s", " ").replace(r"\d", "0")
    s = re.sub(r"(?<!\\)[?*+]", "", s)
    return s


def _read_patterns_text(path: pathlib.Path) -> list[str]:
    rows: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        head = stripped.split("\t", 1)[0]
        if head:
            rows.append(head)
    return rows


@pytest.fixture(name="deny_patterns", scope="module")
def _deny_patterns() -> _PatternList:
    return pyfltr.colloquial.check.load_patterns(pyfltr.colloquial.check.DENY_PATH, kanji_left_boundary=True)


@pytest.fixture(name="allow_patterns", scope="module")
def _allow_patterns() -> _PatternList:
    return pyfltr.colloquial.check.load_patterns(pyfltr.colloquial.check.ALLOW_PATH)


@pytest.fixture(name="overlap_sample", scope="module")
def _overlap_sample(deny_patterns: _PatternList) -> tuple[str, str]:
    for raw in _read_patterns_text(pyfltr.colloquial.check.ALLOW_PATH):
        sample = _expand_pattern(raw)
        for dp, _ in deny_patterns:
            m = dp.search(sample)
            if m:
                return sample, m.group(0)
    pytest.skip("allowlistとdenylistが重複するサンプルが無く、マスキングを検証できない")
    return "", ""


class TestLoadPatterns:
    def test_dictionaries_are_loaded(self, deny_patterns: _PatternList, allow_patterns: _PatternList) -> None:
        assert deny_patterns, "denylist 辞書が空"
        assert allow_patterns, "allowlist 辞書が空"

    def test_all_deny_patterns_have_nonempty_replacements(self, deny_patterns: _PatternList) -> None:
        assert all(replacement is not None and replacement.strip() for _, replacement in deny_patterns)

    def test_skips_comments_and_blanks(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("# header\n\n[xy]\n   \n# tail\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f)
        assert len(patterns) == 1
        compiled, replacement = patterns[0]
        assert compiled.search("x")
        assert replacement is None

    def test_skips_invalid_regex(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("[unclosed\n", encoding="utf-8")
        assert not pyfltr.colloquial.check.load_patterns(f)

    def test_missing_file_returns_empty(self, tmp_path: pathlib.Path) -> None:
        assert not pyfltr.colloquial.check.load_patterns(tmp_path / "missing.txt")

    @pytest.mark.parametrize(
        ("line", "expected_replacement"),
        [
            ("[xy]", None),
            ("[xy]\t候補", "候補"),
            ("[xy]\t", None),
            ("[xy]\t候補\t補足", "候補\t補足"),
        ],
    )
    def test_parses_replacement_column(self, tmp_path: pathlib.Path, line: str, expected_replacement: str | None) -> None:
        f = tmp_path / "p.txt"
        f.write_text(f"{line}\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f)
        assert len(patterns) == 1
        compiled, replacement = patterns[0]
        assert compiled.search("x")
        assert replacement == expected_replacement

    def test_kanji_leading_pattern_does_not_match_after_kanji(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("甲[あいう]\t候補\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f, kanji_left_boundary=True)
        assert len(patterns) == 1
        compiled, _ = patterns[0]
        assert compiled.search("乙甲あその他の処理") is None

    def test_kanji_leading_pattern_still_matches_after_non_kanji(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("甲[あいう]\t候補\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f, kanji_left_boundary=True)
        compiled, _ = patterns[0]
        assert compiled.search("値を甲あ") is not None
        assert compiled.search("甲あ") is not None

    def test_explicit_boundary_pattern_is_not_wrapped_again(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("(?<!丙)甲[あいう]\t候補\n(?!丙)甲[あいう]\t候補\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f, kanji_left_boundary=True)
        assert [compiled.pattern for compiled, _ in patterns] == ["(?<!丙)甲[あいう]", "(?!丙)甲[あいう]"]

    def test_non_kanji_leading_pattern_is_not_wrapped(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("[xy]\t候補\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f, kanji_left_boundary=True)
        assert [compiled.pattern for compiled, _ in patterns] == ["[xy]"]

    def test_multi_kanji_stem_is_not_wrapped(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("甲乙[あいう]\t候補\n甲乙丙\t候補\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f, kanji_left_boundary=True)
        assert [compiled.pattern for compiled, _ in patterns] == ["甲乙[あいう]", "甲乙丙"]

    def test_boundary_is_not_applied_by_default(self, tmp_path: pathlib.Path) -> None:
        f = tmp_path / "p.txt"
        f.write_text("甲[あいう]\n", encoding="utf-8")
        patterns = pyfltr.colloquial.check.load_patterns(f)
        compiled, _ = patterns[0]
        assert compiled.pattern == "甲[あいう]"
        assert compiled.search("乙甲あ") is not None

    def test_allow_patterns_never_equal_deny_patterns(self) -> None:
        deny_texts = set(_read_patterns_text(pyfltr.colloquial.check.DENY_PATH))
        allow_texts = set(_read_patterns_text(pyfltr.colloquial.check.ALLOW_PATH))
        duplicated = sorted(deny_texts & allow_texts)
        assert not duplicated, (
            f"denylistと同一文字列のallowlistエントリーは対象のdenyエントリーを恒久的に無効化する: {duplicated}"
        )


class TestDetectionPolicy:
    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("7. **始めたものは自分で終わらせる。**", []),
            ("# 原則7：始めたものは自分で終わらせる", []),
            ("始めたものは自分で終わらせる。", ["らせる"]),
            ("自分で終わらせる。", ["らせる"]),
            ("7. **まず始めたものは自分で終わらせる。**", ["らせる"]),
            ("7. **始めたものは自分で終わらせる。**を示す", ["らせる"]),
            ("# 原則7：始めたものは自分で終わらせるための方針", ["らせる"]),
            ("7. **始めたものは自分で終わらせる", ["らせる"]),
            ("# 原則7：始めたものは自分で終わらせる。**", ["らせる"]),
        ],
    )
    def test_principle_seven_title(
        self, line: str, expected: list[str], deny_patterns: _PatternList, allow_patterns: _PatternList
    ) -> None:
        text = f"\n{line}\n"
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert [hit[2] for hit in hits] == expected

    @pytest.mark.parametrize("particle", ["を", "へ", "に", "が", "は", "も", "と", "で", "から", "まで", "より"])
    def test_standalone_words_after_particles(
        self, particle: str, deny_patterns: _PatternList, allow_patterns: _PatternList
    ) -> None:
        for word in ("知らせる", "減らせる"):
            text = f"関係者{particle}{word}。"
            assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    @pytest.mark.parametrize(
        "following",
        ["を", "へ", "に", "が", "は", "も", "と", "で", "から", "まで", "より", "の", "だけ", "など", "。", " ", ""],
    )
    def test_recipient_noun(self, following: str, deny_patterns: _PatternList, allow_patterns: _PatternList) -> None:
        text = f"受け手{following}"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_detects_isolated_deny(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"概要は{deny_sub}該当する。"
        assert pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_swallowed_by_allow(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        allow_sample, _ = overlap_sample
        text = f"概要は{allow_sample}該当する。"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_clean_text(self, deny_patterns: _PatternList, allow_patterns: _PatternList) -> None:
        text = "plain ASCII content without Japanese characters.\n"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_empty_deny_detects_nothing(self, allow_patterns: _PatternList) -> None:
        text = "全てのパターンが未登録なら検出は発生しない"
        assert not pyfltr.colloquial.check.scan_text(text, [], allow_patterns)


class TestScanText:
    def test_returns_position_for_match(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"line1\n本文に{deny_sub}末尾\nline3"
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert hits, "検出が無い"
        line_no, col, match_str, snippet, _ = hits[0]
        assert line_no == 2
        assert col >= 1
        assert match_str
        assert "末尾" in snippet

    def test_empty_for_clean_text(self, deny_patterns: _PatternList, allow_patterns: _PatternList) -> None:
        assert not pyfltr.colloquial.check.scan_text("nothing here.\n", deny_patterns, allow_patterns)

    def test_empty_when_no_deny(self, allow_patterns: _PatternList) -> None:
        assert not pyfltr.colloquial.check.scan_text("様々な内容の文字列", [], allow_patterns)

    @pytest.mark.parametrize(
        ("entry_index", "raw_pattern"),
        list(enumerate(_read_patterns_text(pyfltr.colloquial.check.DENY_PATH))),
    )
    def test_every_deny_entry_self_matches(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, entry_index: int, raw_pattern: str
    ) -> None:
        sample = _expand_pattern(raw_pattern)
        if pyfltr.colloquial.check.mask_allowed(sample, allow_patterns) != sample:
            pytest.skip(f"サンプルがallowlistによりマスクされた: {raw_pattern}")
        entry = deny_patterns[entry_index]
        text = f"。{sample}。"
        assert pyfltr.colloquial.check.scan_text(text, [entry], allow_patterns) == [(1, 2, sample, text, entry[1])]

    @pytest.mark.parametrize(
        ("dict_line", "expected_replacement"),
        [
            ("[甲乙]", None),
            ("[甲乙]\t候補", "候補"),
        ],
    )
    def test_returns_replacement(self, tmp_path: pathlib.Path, dict_line: str, expected_replacement: str | None) -> None:
        f = tmp_path / "p.txt"
        f.write_text(f"{dict_line}\n", encoding="utf-8")
        deny = pyfltr.colloquial.check.load_patterns(f)
        hits = pyfltr.colloquial.check.scan_text("abc 甲 def", deny, [])
        assert hits
        _, _, _, _, replacement = hits[0]
        assert replacement == expected_replacement

    @pytest.mark.parametrize("raw_pattern", _read_patterns_text(pyfltr.colloquial.check.ALLOW_PATH))
    def test_every_allow_entry_masks_deny_overlap(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, raw_pattern: str
    ) -> None:
        samples = {_expand_pattern(raw_pattern, pick=pick) for pick in range(len(raw_pattern))}
        assert all(re.search(raw_pattern, sample) for sample in samples), f"サンプル生成不能: {raw_pattern}"
        assert any(pyfltr.colloquial.check.scan_text(sample, deny_patterns, []) for sample in samples), (
            f"denylistのどのエントリーとも重複しない: {raw_pattern}。不要なら削除する"
        )
        for sample in samples:
            assert not pyfltr.colloquial.check.scan_text(sample, deny_patterns, allow_patterns)

    @pytest.mark.parametrize("text", ["蓄積も", "集積も", "面積も"])
    def test_compound_followed_by_particle_is_not_detected(
        self,
        deny_patterns: _PatternList,
        allow_patterns: _PatternList,
        text: str,
    ) -> None:
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    @pytest.mark.parametrize(
        "text",
        [
            "部品を海外へ輸出する手順を整理した。",
            "予算から支出する費目を分類する。",
            "基金へ拠出する金額を決める。",
            "式典を演出する担当を決めた。",
            "新しい市場へ進出する計画を検討する。",
            "二酸化炭素を排出する量を計測する。",
            "鉱山から産出する資源を調べる。",
            "新たな価値を創出する取り組みを進める。",
            "仕様の作り込みを進める。",
            "遭難者を救出する体制を整える。",
            "作業時間を捻出する工夫が要る。",
            "代表を選出する手続きを定める。",
            "異物を摘出する処置を行った。",
            "一部の値だけが突出する傾向がある。",
            "閉じた画面から脱出する操作を案内する。",
            "同種の不具合が続出する状況になった。",
            "別の部署へ転出する人員を把握する。",
            "個人情報が流出する事故を防ぐ。",
            "確保した資源を放出する判断を下す。",
            "不満が噴出する場面もあった。",
            "必要な資材を供出する側の負担を考える。",
            "溶液から結晶が析出する条件を調べる。",
            "担当者が外出する時間帯を避ける。",
            "機材を貸出する窓口を設ける。",
            "この設定が有効かどうかを確認する。",
            "指定した項目が無効かどうかを判定する。",
            "提案が実効かどうかは運用次第である。",
            "新しい規約の発効から一年が経過した。",
            "証明書の失効から復旧するまでの手順を示す。",
            "請求権の時効から起算して判断する。",
            "他部門と交流する機会を設ける。",
            "別の作業班と合流する地点を決める。",
            "排水が逆流する事象を防ぐ。",
            "資金が還流する仕組みを説明する。",
            "空気が対流する経路を図示する。",
            "議論が漂流する状況を避ける。",
            "貯水池から放流する量を調整する。",
            "交流を整流する回路を組む。",
            "経路を分流する仕組みを導入する。",
            "上流しか対象にしない設計は破綻する。",
            "下流しか変更できない制約がある。",
            "主流しか想定しない実装は脆い。",
            "本流しか追跡していない。",
            "源流そのものを辿って原因を探す。",
            "支流そのものは対象外とする。",
            "電流そのものを測定する必要がある。",
            "直流そのものを扱う回路である。",
            "気流そのものの変化を記録する。",
            "業界の潮流そのものを読み違えた。",
            "海流そのものの向きを観測する。",
            "乱流そのものを数値的に解く。",
            "層流そのものの安定性を検討する。",
            "水流そのものの強さを調整する。",
            "不要な登録を抹消する処理を追加した。",
            "予備費を費消する前に承認を得る。",
            "これまでの成果が帳消しになる。",
            "必須項目の欠落として記録する。",
            "手順の脱落として扱い再実行する。",
            "順位の転落として説明できる。",
            "価格の下落として観測された。",
            "利用者数の急落として現れた。",
            "相場の暴落として記録に残る。",
            "地盤の崩落として報告された。",
            "機体の墜落として調査が始まった。",
            "拠点の陥落として記述されている。",
            "周辺の集落として地図に載る。",
            "産業の没落として語られる。",
            "組織の堕落として批判された。",
            "品質の低落として現れる。",
            "植物の群落として観察される。",
            "選択範囲を切り取りする操作を割り当てる。",
            "編集メニューへ切り取り(&T)を追加する。",
            "秒以下を切り捨てた値を記録する。",
            "小数点以下を切り上げる処理を追加した。",
            "指定したポートで待ち受ける処理を開始する。",
            "常駐プロセスが8080番で待ち受けた。",
            "出力が`該当0件:`の行から成る。",
            "次の行から読む。",
            "次の行こそ重要。",
            "この行くらいは残す。",
            "対象がどの行かを示す。",
        ],
    )
    def test_allowlisted_compound_forms_are_not_detected(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, text: str
    ) -> None:
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    @pytest.mark.parametrize(
        "text",
        [
            "重要なのは検証手順の再現性である。",
            "最重要なのは計測条件を明示することである。",
            "設計上の課題へ正面から向き合う。",
            "真正面から論点を扱う。",
            "この方式は有効と言える。",
            "移行作業は完了したと言えます。",
            "設定が誤っているのではないかと思われる。",
            "原因は別にあるのではないかと思います。",
            "見直しが必要ではないでしょうか。",
            "原因は設定の不足ではないでしょうか？",
            "本節では手順を説明したいと思います。",
            "今後も改善を続けていきたいと思いますが、期限は未定である。",
            "設定を変更してみてください。",
            "手元の環境で試してみて下さい。",
            "効果は一概には言えません。",
            "適用の可否は一概に判断できない。",
            "以下はあくまで一例である。",
            "これはあくまでも一例に過ぎない。",
            "扱いにくいという声もあります。",
            "改善を求めるという声が多い。",
            "運用が容易という側面もあります。",
            "保守性という側面から評価する。",
            "常に成功するとも限りません。",
            "安全であるとも限らない。",
            "一般に有効と言われています。",
            "古くから安全と言われてきた。",
            "計測を終えた。驚くべきことに、誤差は縮小した。",
            "準備は整った。驚くべきことに、失敗は一件も無かった。",
            "計測を終えた。興味深いことに、傾向が反転した。",
            "条件を変えた。興味深いことに、結果は同じだった。",
            "対応は大きく分けて3つある。",
            "手順は大きく分けて二種類ある。",
            "ここからが本題である。",
            "前置きは以上とし、ここからが本題だ。",
            "本節では要件を改めて整理する。",
            "対象範囲を改めて整理しておく。",
            "地に足のついた設計を選ぶ。",
            "地に足が着いた運用へ移行する。",
            "受けが良い構成を選ぶ。",
            "行かない。",
            "行かせる。",
            "行きます。",
            "行こう。",
            "行くらしい。",
            "この手法は向いています。",
            "この手法は向いていました。",
            "この手法は向いていない。",
            "この手法は向いていません。",
            "この手法は向いてました。",
            "原因が見えた。",
            "原因が見えて対処した。",
            "原因が見えます。",
            "原因が見えない。",
            "原因が見えません。",
            "原因が見えず困った。",
            "データが流れた。",
            "データが流れて保存される。",
            "データが流れます。",
            "データが流れない。",
            "データが流れず終了した。",
            "これで足りた。",
            "これで足りて余る。",
            "これで足ります。",
            "これで足りない。",
            "これで足りません。",
            "驚くべきことに、処理時間が半分になった。",
            "興味深いことに、同じ結果が得られた。",
            "- 驚くべきことに、処理時間が半分になった。",
            "1. 興味深いことに、同じ結果が得られた。",
            "# 驚くべきことに、処理時間が半分になった",
            "  驚くべきことに、処理時間が半分になった。",
            "なぜか？驚くべきことに、処理時間が半分になった。",
            "終わった！興味深いことに、同じ結果が得られた。",
            "\ufeff驚くべきことに、処理時間が半分になった。",
        ],
    )
    def test_added_entries_detect_positive_boundary_samples(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, text: str
    ) -> None:
        assert pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    @pytest.mark.parametrize(
        "text",
        [
            "重要な設計判断を記録する。",
            "この確認手順は重要である。",
            "正面図を添付する。",
            "建物の正面に案内板を置く。",
            "深い階層の設定値を確認する。",
            "原因を掘り下げて調べる。",
            "原因を深掘りする。",
            "仕様を深掘りした結果を示す。",
            "速度と言えば計測条件が前提になる。",
            "品質が十分とは言えない。",
            "設定が誤っているかもしれない。",
            "原因は別にあるだろう。",
            "必要ではないでしょうかという問い合わせがあった。",
            "見直しが必要ではないだろうか。",
            "本節では手順を説明したいと考える。",
            "改善は今後も続くと考える。",
            "まず手元の環境で試してみる。",
            "詳細は付録の一覧を参照する。",
            "大概の傾向は把握できている。",
            "概算の値を先に示す。",
            "以下はあくまで暫定の値である。",
            "一例を挙げて説明する。",
            "音声の設定を確認する。",
            "声明の全文を掲載する。",
            "側面図を添付する。",
            "この課題は多面的な側面を持つ。",
            "安全であるとは限らない。",
            "制限値を超えた場合は停止する。",
            "一般に有効と言われる。",
            "担当者から直接そう聞いた。",
            "驚くべき精度を記録した。",
            "そこで驚くべきことに気づいた。",
            "興味深い結果が得られた。",
            "調査で興味深いことが分かった。",
            "これは驚くべきことに、処理時間が半分になった例である。",
            "処理を大きく分けて記述する。",
            "工程を大きく分けておく。",
            "本題へ入る前に前提を示す。",
            "本題は別の資料にある。",
            "対象範囲を改めて確認する。",
            "要件を一覧へ整理する。",
            "両足を地に着けた姿勢で測定する。",
            "手元の資材は足りている。",
            "モデル追加の依頼を受けた主体を明示する。",
            "設定ファイルが壊れた場合は再生成する。",
            "処理が落ちた原因を記録する。",
            "一時ファイルを捨てる。",
            "不要な定義を詰めた。",
            "設定値を当てる対象を確定する。",
            "候補を一覧へ入れる。",
            "要求を投げる先を明示する。",
            "計画を立てて実施する。",
            "書式を右へ寄せない。",
            "仕様通りに振る舞った。",
            "仕様通りに振る舞わない。",
            "仕様通りに振る舞えばよい。",
            "条件が成り立ちます。",
            "条件が成り立ち、処理を続ける。",
            "フラグが立ちます。",
            "bit 0が立った。",
            "bit 0が立ちます。",
            "値を受け渡す。",
            "値を受け渡した。",
            "範囲を切り詰めます。",
            "処理の流れまで説明する。",
            "処理の流れなどを示す。",
            "処理の流れより結果を優先する。",
            *(
                f"対象を{stem}{ending}。"
                for stem in ("当て", "受け", "落ち", "壊れ", "立て", "詰め", "投げ", "寄せ")
                for ending in ("ます", "ました", "ません", "ずに終える", "れば済む", "よう")
            ),
        ],
    )
    def test_added_entries_ignore_negative_boundary_samples(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, text: str
    ) -> None:
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("値が食い違う。", [("食い違う", "一致しない")]),
            ("値が食い違った。", [("食い違っ", "一致しない")]),
            ("時間を食う。", [("食う", "消費する")]),
            ("時間を食い、遅れる。", [("食い", "消費する")]),
        ],
    )
    def test_overlapping_stems_report_one_diagnostic(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, text: str, expected: list[tuple[str, str]]
    ) -> None:
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert [(hit[2], hit[4]) for hit in hits] == expected


class TestMaskAllowed:
    def test_preserves_length(self, allow_patterns: _PatternList, overlap_sample: tuple[str, str]) -> None:
        allow_sample, _ = overlap_sample
        text = f"abc{allow_sample}xyz"
        masked = pyfltr.colloquial.check.mask_allowed(text, allow_patterns)
        assert len(masked) == len(text)
        assert masked != text
        assert masked.startswith("abc")
        assert masked.endswith("xyz")


class TestMaskBlockquoteLines:
    def test_replaces_blockquote_with_spaces(self) -> None:
        text = "本文1\n> 引用文の例示\n本文2\n"
        masked = pyfltr.colloquial.check.mask_blockquote_lines(text)
        assert len(masked) == len(text)
        assert masked.splitlines() == ["本文1", " " * len("> 引用文の例示"), "本文2"]

    def test_keeps_non_blockquote_unchanged(self) -> None:
        text = "通常段落\nもう一行\n"
        assert pyfltr.colloquial.check.mask_blockquote_lines(text) == text

    def test_blockquote_without_space_after_marker(self) -> None:
        text = ">引用文\n本文\n"
        masked = pyfltr.colloquial.check.mask_blockquote_lines(text)
        assert masked.splitlines() == [" " * len(">引用文"), "本文"]

    def test_marker_in_middle_of_line_is_not_masked(self) -> None:
        text = "比較 a > b の表記\n"
        assert pyfltr.colloquial.check.mask_blockquote_lines(text) == text

    def test_empty_text(self) -> None:
        assert pyfltr.colloquial.check.mask_blockquote_lines("") == ""


class TestMaskFencedCodeBlocks:
    def test_replaces_backtick_fenced_block_inner_lines(self) -> None:
        text = "本文1\n```\n内側の文\n```\n本文2\n"
        masked = pyfltr.colloquial.check.mask_fenced_code_blocks(text)
        assert len(masked) == len(text)
        assert masked.splitlines() == ["本文1", "```", " " * len("内側の文"), "```", "本文2"]

    def test_replaces_tilde_fenced_block_inner_lines(self) -> None:
        text = "~~~\n内側\n~~~\n"
        masked = pyfltr.colloquial.check.mask_fenced_code_blocks(text)
        assert masked.splitlines() == ["~~~", " " * len("内側"), "~~~"]

    def test_close_requires_same_marker_char(self) -> None:
        text = "```\n内側\n~~~\n後続\n"
        masked = pyfltr.colloquial.check.mask_fenced_code_blocks(text)
        assert masked.splitlines() == ["```", " " * len("内側"), " " * len("~~~"), " " * len("後続")]

    def test_close_allows_longer_marker(self) -> None:
        text = "```\n内側\n````\n後続\n"
        masked = pyfltr.colloquial.check.mask_fenced_code_blocks(text)
        assert masked.splitlines() == ["```", " " * len("内側"), "````", "後続"]

    def test_unclosed_fence_masks_until_end(self) -> None:
        text = "```\n内側1\n内側2\n"
        masked = pyfltr.colloquial.check.mask_fenced_code_blocks(text)
        assert masked.splitlines() == ["```", " " * len("内側1"), " " * len("内側2")]

    def test_text_without_fence_unchanged(self) -> None:
        text = "通常段落\nもう一行\n"
        assert pyfltr.colloquial.check.mask_fenced_code_blocks(text) == text

    def test_empty_text(self) -> None:
        assert pyfltr.colloquial.check.mask_fenced_code_blocks("") == ""


class TestMaskInlineCode:
    def test_replaces_inline_code_content(self) -> None:
        text = "本文1 `内側の文` 本文2\n"
        masked = pyfltr.colloquial.check.mask_inline_code(text)
        assert len(masked) == len(text)
        assert masked == "本文1 `" + " " * len("内側の文") + "` 本文2\n"

    def test_replaces_multiple_spans_in_one_line(self) -> None:
        text = "`前` と `後`\n"
        masked = pyfltr.colloquial.check.mask_inline_code(text)
        assert masked == "`" + " " * len("前") + "` と `" + " " * len("後") + "`\n"

    def test_double_backtick_span(self) -> None:
        text = "``内側``\n"
        masked = pyfltr.colloquial.check.mask_inline_code(text)
        assert masked == "``" + " " * len("内側") + "``\n"

    def test_unclosed_backtick_unchanged(self) -> None:
        text = "閉じない `内側\n次行\n"
        assert pyfltr.colloquial.check.mask_inline_code(text) == text

    def test_does_not_span_lines(self) -> None:
        text = "前の行 `開始\n終了` 次の行\n"
        assert pyfltr.colloquial.check.mask_inline_code(text) == text

    def test_fence_marker_line_unchanged(self) -> None:
        text = "```\n本文\n```\n"
        assert pyfltr.colloquial.check.mask_inline_code(text) == text

    def test_empty_text(self) -> None:
        assert pyfltr.colloquial.check.mask_inline_code("") == ""


class TestInlineCodeSkipIntegration:
    def test_scan_text_skips_inside_inline_code(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"説明 `{deny_sub}` の解説\n"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_scan_text_detects_outside_inline_code(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"`{deny_sub}`の説明\n本文の{deny_sub}該当\n"
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert hits, "インラインコード外側の検出が必要"
        assert all(line_no == 2 for line_no, _, _, _, _ in hits)


class TestPotentialFormPolicy:
    @pytest.mark.parametrize(
        "sentence",
        [
            "この設定は全ての環境で使える",
            "手順書は誰でも書ける",
            "設定ファイルは人が読める",
            "この経路で目的の状態まで行ける",
        ],
    )
    def test_potential_forms_are_not_detected(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, sentence: str
    ) -> None:
        assert not pyfltr.colloquial.check.scan_text(sentence, deny_patterns, allow_patterns)

    def test_remaining_entries_keep_detection(self, deny_patterns: _PatternList, allow_patterns: _PatternList) -> None:
        for raw, entry in zip(_read_patterns_text(pyfltr.colloquial.check.DENY_PATH), deny_patterns, strict=True):
            sample = _expand_pattern(raw)
            if sample:
                assert pyfltr.colloquial.check.scan_text(sample, [entry], allow_patterns) == [(1, 1, sample, sample, entry[1])]


class TestNaturalWrittenLanguage:
    @pytest.mark.parametrize(
        "sentence",
        [
            "設定ファイルを作る。",
            "候補を一覧へ入れた。",
            "結果を画面に出す。",
            "カードを端末に差し込む。",
            "一時ファイルを捨てた。",
            "結果をファイルへ書き出す。",
            "不要なファイルを消す。",
            "実行結果を見る。",
        ],
    )
    def test_clear_actions_are_allowed_without_masking(self, deny_patterns: _PatternList, sentence: str) -> None:
        assert not pyfltr.colloquial.check.scan_text(sentence, deny_patterns, [])


class TestBlockquoteSkipIntegration:
    @pytest.mark.parametrize(
        ("template", "should_hit"),
        [
            ("> {sub}\n", False),
            (">{sub}\n", False),
            ("> 別文\n本文に{sub}該当\n", True),
            ("文中の > {sub}該当\n", True),
        ],
    )
    def test_scan_text_blockquote_handling(
        self,
        deny_patterns: _PatternList,
        allow_patterns: _PatternList,
        overlap_sample: tuple[str, str],
        template: str,
        should_hit: bool,
    ) -> None:
        _, deny_sub = overlap_sample
        text = template.format(sub=deny_sub)
        assert bool(pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)) is should_hit

    def test_scan_text_skips_blockquote_line(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"> {deny_sub}該当\n"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_scan_text_detects_following_non_blockquote(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"> 引用部の{deny_sub}該当\n本文の{deny_sub}該当\n"
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert hits, "本文側の検出が必要"
        assert all(line_no == 2 for line_no, _, _, _, _ in hits)


class TestFencedCodeSkipIntegration:
    def test_scan_text_skips_inside_fence(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"```\n{deny_sub}該当\n```\n"
        assert not pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)

    def test_scan_text_detects_outside_fence(
        self, deny_patterns: _PatternList, allow_patterns: _PatternList, overlap_sample: tuple[str, str]
    ) -> None:
        _, deny_sub = overlap_sample
        text = f"```\nフェンス内の{deny_sub}該当\n```\n本文の{deny_sub}該当\n"
        hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
        assert hits, "フェンス外側の検出が必要"
        assert all(line_no == 4 for line_no, _, _, _, _ in hits)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("abc\n驚くべきことに、速い\n", [(2, 1, "驚くべきことに、速い")]),
        ("abc\r\n驚くべきことに、速い\r\n", [(2, 1, "驚くべきことに、速い")]),
        ("`日本語`\n\n```\n日本語\n```\n驚くべきことに、速い", [(6, 1, "驚くべきことに、速い")]),
        ("bit\n\n3が立つ\n", []),
        ("ascii only\n", []),
    ],
)
def test_ascii_lines_keep_positions(
    text: str, expected: list[tuple[int, int, str]], deny_patterns: _PatternList, allow_patterns: _PatternList
) -> None:
    hits = pyfltr.colloquial.check.scan_text(text, deny_patterns, allow_patterns)
    assert [(line, column, excerpt) for line, column, _, excerpt, _ in hits] == expected


def test_match_across_ascii_line_keeps_position() -> None:
    deny: _PatternList = [(re.compile(r"\n語"), None)]
    hits = pyfltr.colloquial.check.scan_text("abc\r\n語\n", deny, [])
    assert [(line, column, excerpt) for line, column, _, excerpt, _ in hits] == [(1, 5, "abc\r\n語")]
