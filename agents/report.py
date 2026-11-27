"""멀티 agent 결과를 매일 리포트 HTML 섹션으로 렌더링.

daily_report.py의 스타일(CSS 클래스, badge, name_link, fmt_px)을 그대로 쓴다.
render()는 (시장 심리 카드 HTML, agent 판단 섹션 HTML)을 돌려준다. 결과 파일이 없으면 빈 문자열.
"""
import html, json, os, re

from collect.config import DATA

E = html.escape
VERDICT = {"positive": ("긍정", "--up"), "neutral": ("중립", "--muted"), "negative": ("부정", "--down")}
DECISION_COLOR = {"매수": "--up", "관망": "--warn", "제외": "--down", "확대": "--up", "유지": "--warn", "축소": "--down"}
SCENARIO = {"breakout": "돌파 진입", "pullback": "눌림 진입", "wait": "관망"}
FLAG_KO = {"overheated": "과열", "earnings_soon": "실적 임박", "high_valuation": "고평가", "low_liquidity": "거래 부족",
           "theme_fading": "테마 약화", "data_missing": "데이터 부족", "event_risk": "이벤트 위험"}
RISK_KO = {"R1": "R1 이벤트성 테마·과열·고평가", "R2": "R2 손절가 +2% 이내", "R3": "R3 미해소 이벤트+실적 임박",
           "R4": "R4 설명 안 되는 모순"}
STOCK_COLS = 8


def _load(kind, as_of):
    p = os.path.join(DATA, kind, f"{as_of}.json")
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _badge(text, color):
    return f"<span class=badge style='--c:var({color})'>{E(text)}</span>"


def _link(url, text):
    u = str(url or "")
    if not u.startswith(("http://", "https://")):
        return E(text)
    return f"<a href='{E(u)}' target=_blank rel=noopener>{E(text)}</a>"


def _sources(srcs, n=3):
    out = [_link(s.get("url"), (s.get("title") or "출처")[:40] + (f" ({s['date']})" if s.get("date") else ""))
           for s in (srcs or [])[:n]]
    return "<div class=sub>출처: " + " · ".join(out) + "</div>" if out else ""


_SUFFIX = re.compile(r"\s+(Common Stock|Ordinary Shares|American Depositary Shares|Class [A-C].*|Inc\.|Corporation|Corp\.|"
                     r"Company \(The\)|Co\.|plc|Ltd\.?|S\.A\.|N\.V\.)(?=\s|,|$).*$", re.I)


def short_name(name):
    """Nasdaq 정식 명칭에서 'Common Stock', 'Inc.' 같은 접미사를 뗀다 (표시용)."""
    n = re.sub(r",?\s+(Inc\.|Corp\.|Ltd\.)", "", name or "")
    n = _SUFFIX.sub("", n).strip(" ,")
    return n or name


def _pct(x, d=1):
    return "-" if x is None else f"{x:+.{d}f}%"


# ---------- 시장 심리 ----------

def _rating_color(score):
    if score is None:
        return "--muted"
    return "--fall" if score < 45 else "--rise" if score > 55 else "--muted"  # 공포는 파랑, 탐욕은 빨강


def sentiment_section(col, dr):
    s = (col or {}).get("sentiment") or {}
    cards = []
    spec = [("us_cnn", "미국 공포·탐욕 (CNN)", True), ("us_vix", "미국 VIX", False),
            ("kr", "한국 공포·탐욕 (합성)", True), ("crypto", "코인 공포·탐욕", True)]
    for key, label, is_score in spec:
        v = s.get(key)
        if not v:
            continue
        hist = [x for _, x in v.get("history") or [] if x is not None]
        if is_score:
            val, rating = v.get("score"), v.get("rating") or "-"
            color = _rating_color(val)
            extra = (f"1주 전 {v['prev_week']:.0f} · 1개월 전 {v['prev_month']:.0f}" if key == "us_cnn"
                     else "1년 백분위 평균" if key == "kr" else "참고 지표")
            main = f"{val:.0f}" if val is not None else "-"
        else:
            val = v.get("value")
            rating = "안정" if val < 15 else "보통" if val <= 25 else "불안"
            color = "--fall" if val > 25 else "--muted"
            main = f"{val:.2f}"
            extra = f"전일 대비 {_pct(v.get('chg_1d'))}"
        spark = dr._spark(hist) if len(hist) >= 2 else ""
        cards.append(f"<div class='card mk'><div class=ct><b>{E(label)}</b><span class=sub>{E(str(v.get('as_of', ''))[5:10])}</span></div>"
                     f"<div class=mkp>{main} <span style='font-size:13px;color:var({color})'>{E(rating)}</span></div>"
                     f"{spark}<div class=sub>{E(extra)}</div></div>")
    if not cards:
        return ""
    return ("<div class=mkgrid>" + "".join(cards) + "</div>"
            "<div class=sub style='margin-top:4px'>공포·탐욕 지수는 0~100(낮을수록 공포) · 한국은 VKOSPI 소스가 없어 KOSPI 200 추세·변동성·"
            "구성종목 강도·원/달러로 만든 자체 합성 지수 · 판정 규칙에는 쓰지 않고 참고로만 표시</div>")


# ---------- agent 판단 ----------

def _verdict_cell(a, extra=""):
    if not a:
        return f"<td>{_badge('N/A', '--muted')}</td>"
    text, color = VERDICT.get(a.get("verdict"), ("-", "--muted"))
    adj = ""
    if a.get("adjusted_from"):
        adj = f" <span class=sub title='{E(a.get('adjust_reason', ''))}'>({VERDICT[a['adjusted_from']][0]}→조정)</span>"
    reason = (a.get("reasons") or [""])[0]
    return (f"<td style='white-space:normal;min-width:110px'>{_badge(text, color)}{adj}{extra}"
            f"<div class=sub>{E(reason)}</div></td>")


def _scenario_cell(c, dr):
    t = c["id"]
    tech = c["analysis"].get("technical") or {}
    sc = tech.get("scenario") or "wait"
    lv = c["levels"].get("pullback" if sc == "pullback" else "breakout") or {}
    entry, stop = lv.get("entry"), lv.get("stop")
    risk = f"{(entry - stop) / entry * 100:.1f}%" if entry and stop and stop < entry else "-"
    return (f"<td class=num>{E(SCENARIO.get(sc, sc))}<div class=sub>진입 {dr.fmt_px(t, entry)} · 손절 {dr.fmt_px(t, stop)}</div>"
            f"<div class=sub>위험폭 {risk}</div></td>")


def _origin(c, sel_note):
    o = []
    for x in c.get("origin", []):
        if x.startswith("theme:"):
            o.append("테마 " + x[6:])
        elif x == "volume":
            o.append("거래대금" + (f" {c['volume']['rank']}위" if c["volume"].get("rank") else ""))
        elif x == "fixed":
            o.append("고정 ETF")
    return " · ".join(o)


def _detail_row(c, d, cols):
    """종목 행 아래 전체 폭: 조정자 서술, 확인할 점, 리스크 반론, 뉴스 이벤트."""
    parts = []
    co = d.get("coordinator")
    if co:
        parts.append(f"<span class=ailbl>조정자</span>{E(co['summary'])}")
        if co.get("checkpoints"):
            parts.append("<div class=aiflags>" + "".join(f"<span class=aiflag>확인: {E(x)}</span>" for x in co["checkpoints"]) + "</div>")
    r = d.get("risk") or {}
    if r.get("counterpoints"):
        parts.append("<div><span class=ailbl>리스크 반론</span>" + E(" / ".join(r["counterpoints"])) + "</div>")
    n = c["analysis"].get("news") or {}
    evs = n.get("events") or []
    if evs:
        parts.append("<div><span class=ailbl>뉴스·공시</span>" + " · ".join(
            _link(e["url"], f"{e['date'][5:]} {e['title'][:40]}") + f" <span class=sub>({E(e['impact'])})</span>" for e in evs[:4]) + "</div>")
    flags = sorted({f for a in c["analysis"].values() if a for f in a.get("flags") or []} | set(c["base"]["flags"]))
    if flags:
        parts.append("<div class=aiflags>" + "".join(f"<span class=aiflag>{E(FLAG_KO.get(f, f))}</span>" for f in flags) + "</div>")
    if not parts:
        return ""
    return (f"<tr class=ai style='--c:var({DECISION_COLOR.get(d['decision'], '--muted')})'><td colspan={cols}>"
            + "".join(parts) + "</td></tr>")


def _stock_rows(items, cards, dr):
    rows = []
    for d in items:
        c = cards.get(d["id"])
        if not c:
            continue
        t = c["id"]
        fund = c.get("fund") or {}
        grade = fund.get("grade", "N/A")
        fextra = f" {_badge(grade, dr.GRADE_COLOR.get(grade, '--muted'))}"
        risk = d.get("risk") or {}
        rtext, rcolor = VERDICT.get(risk.get("verdict"), ("-", "--muted"))
        rsub = ", ".join(RISK_KO.get(x, x) for x in risk.get("triggers", [])) or "R1~R4 해당 없음"
        sub = _detail_row(c, d, STOCK_COLS)
        rows.append(
            f"<tr{' class=hasai' if sub else ''}><td style='white-space:normal;min-width:170px'>{dr.name_link(t, short_name(c['name']), c.get('exch'))}"
            f"<div class=sub>{E(t)} · {E(_origin(c, None))}</div>"
            f"<div class=sub>{dr.fmt_px(t, c['price']['close'])} · 20일 {_pct(c['price']['chg_20d'])} · RSI {c['trend']['rsi']:.0f}</div></td>"
            f"<td>{dr.badge(c['trend']['state'])}</td>{_scenario_cell(c, dr)}"
            f"{_verdict_cell(c['analysis'].get('technical'))}{_verdict_cell(c['analysis'].get('fundamental'), fextra)}"
            f"{_verdict_cell(c['analysis'].get('news'))}"
            f"<td style='white-space:normal;min-width:100px'>{_badge(rtext, rcolor)}<div class=sub>{E(rsub)}</div></td>"
            f"<td style='white-space:normal;min-width:130px'>{_badge(d['decision'], DECISION_COLOR[d['decision']])}"
            f"<div class=sub>{E(', '.join(d['rule_reasons']))}</div></td></tr>{sub}")
    return rows


STOCK_HEAD = ("<thead><tr><th>종목</th><th>추세</th><th>시나리오</th><th>기술</th><th>재무</th><th>뉴스</th>"
              "<th>리스크</th><th>판정·근거</th></tr></thead>")


def _stock_table(rows, empty):
    if not rows:
        return f"<p class=empty>{empty}</p>"
    return f"<div class=tw><table>{STOCK_HEAD}<tbody>{''.join(rows)}</tbody></table></div>"


def _etf_table(items, cards, dr):
    rows = []
    for d in items:
        c = cards.get(d["id"])
        if not c:
            continue
        t = c["id"]
        p = c["analysis"].get("portfolio") or {}
        stance = p.get("stance")
        n = c["analysis"].get("news") or {}
        sub = _detail_row(c, d, 6)
        rows.append(
            f"<tr{' class=hasai' if sub else ''}><td>{dr.name_link(t, c['name'], c.get('exch'))}<div class=sub>{E(t)}</div></td>"
            f"<td>{dr.badge(c['trend']['state'])}<div class=sub>{dr.fmt_px(t, c['price']['close'])} · 20일 {_pct(c['price']['chg_20d'])}"
            f" · 고점 대비 {_pct(c['trend']['dist_52w_high'])}</div></td>"
            f"{_verdict_cell(c['analysis'].get('technical'))}"
            f"<td style='white-space:normal;min-width:180px'>{_badge(stance, DECISION_COLOR.get(stance, '--muted')) if stance else '-'}"
            f"<div class=sub>{E((p.get('reasons') or [''])[0])}</div></td>"
            f"<td style='white-space:normal;min-width:180px'>{E((n.get('reasons') or ['-'])[0])}</td>"
            f"<td style='white-space:normal'>{_badge(d['decision'], DECISION_COLOR[d['decision']])}"
            f"<div class=sub>{E(', '.join(d['rule_reasons']))}</div></td></tr>{sub}")
    if not rows:
        return "<p class=empty>고정 ETF 분석 결과 없음</p>"
    return ("<div class=tw><table><thead><tr><th>ETF</th><th>추세</th><th>기술</th><th>비중 의견 (포트폴리오 agent, 참고)</th>"
            "<th>매크로 (뉴스 agent)</th><th>판정·근거</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def _theme_table(sel, dr):
    rows = []
    for t in sel.get("themes", []):
        l = t.get("llm") or {}
        f = t["facts"]
        ret = (f"5일 {_pct(f.get('ret_5d'))} · 20일 {_pct(f.get('ret_20d'))}<div class=sub>상승 종목 {f['rise_ratio'] * 100:.0f}% · "
               f"거래대금 {f['value_ratio']:.2f}배</div>" if t["market"] == "KR" else
               f"{E(t.get('etf', ''))} 5일 {_pct(f.get('etf_chg_5d'))} · 20일 {_pct(f.get('etf_chg_20d'))}")
        nature = (f"{_badge(l.get('nature', '불명'), '--turn' if l.get('nature') == '이벤트성' else '--trend' if l.get('nature') == '구조적' else '--muted')}"
                  f"<div class=sub>지속성 {E(l.get('durability', '-'))}</div>") if l else _badge("N/A", "--muted")
        cand = {c["sym"]: c for c in sel.get("candidates", [])}
        stocks = " · ".join(dr.name_link(s, cand[s]["name"], cand[s].get("exch")) for s in t.get("stocks", []) if s in cand)
        drv = E(l.get("driver", "")) + ("<div class=sub>출처 확인 안 됨</div>" if l.get("unverified") else _sources(l.get("sources")))
        rows.append(f"<tr><td><b>{E(t['name'])}</b><div class=sub>{t['market']} · 점수 {t['score']:.0f}</div></td>"
                    f"<td class=num>{ret}</td><td>{nature}</td><td style='white-space:normal;min-width:320px'>{drv}</td>"
                    f"<td style='white-space:normal'>{stocks or '-'}</td></tr>")
    if not rows:
        return "<p class=empty>조건(20일 수익률 플러스, 유동성·추세 통과 종목 1개 이상)을 만족하는 테마 없음</p>"
    summ = " ".join(f"<b>{k}</b> {E(v)}" for k, v in (sel.get("theme_summary") or {}).items() if v)
    return ((f"<p class=sub>{summ}</p>" if summ else "")
            + "<div class=tw><table><thead><tr><th>테마</th><th>수익률</th><th>성격</th><th>상승 이유 (LLM, 출처 기반)</th>"
              "<th>선정 종목</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


def _volume_table(sel, dr):
    cand = {c["sym"]: c for c in sel.get("candidates", [])}
    rows = []
    for mk in ("KR", "US"):
        for s in (sel.get("volume") or {}).get(mk, []):
            c = cand.get(s)
            if not c:
                continue
            v = c.get("volume_llm") or {}
            m = c["metrics"]
            why = E(v.get("surge_reason", "-")) + ("<div class=sub>출처 확인 안 됨</div>" if v.get("unverified") else _sources(v.get("sources"), 2))
            rows.append(f"<tr><td>{dr.name_link(s, short_name(c['name']), c.get('exch'))}<div class=sub>{E(s)} · {mk}</div></td>"
                        f"<td class=num>{c.get('volume_rank', '-')}위<div class=sub>20일 평균의 {m['value_ratio_20d']:.2f}배</div></td>"
                        f"<td class=num>{_pct(m['chg_1d'])}<div class=sub>20일 {_pct(m['chg_20d'])}</div></td>"
                        f"<td>{dr.badge(c['trend']['state'])}</td><td>{_badge(v.get('category', 'N/A'), '--muted')}</td>"
                        f"<td style='white-space:normal;min-width:320px'>{why}</td></tr>")
    if not rows:
        return "<p class=empty>조건(거래대금 상위 100 중 상승추세 유지·상승전환 확인)을 만족하는 종목 없음</p>"
    return ("<div class=tw><table><thead><tr><th>종목</th><th>거래대금 순위</th><th>등락</th><th>추세</th><th>분류</th>"
            "<th>거래대금 증가 이유 (LLM, 출처 기반)</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>")


CRITERIA = """<div class="tw"><table class="crit"><tbody>
<tr><td><b>선정 a. 테마</b></td><td>한국: 네이버 테마 중 당일 등락률·상승 종목 비율 상위 30개 → 5일·20일 수익률, 상승 종목 비율, 거래대금 증가율 점수 상위 3개(20일 수익률 플러스) · 미국: 테마 ETF 20개 중 5일·20일 수익률, 50일선 추세 점수 상위 3개 · 테마당 상승 계열 추세 + 20일 평균 거래대금 100억원(미국 5천만 달러) 이상 종목 2개</td></tr>
<tr><td><b>선정 b. 거래대금</b></td><td>시장별 거래대금 상위 100 중 상승추세 유지·상승전환 확인 종목을 거래대금 배율·20일 수익률 순위로 4개 (ETF·스팩·우선주·당일 +25% 초과 제외, RSI 75 초과 감점)</td></tr>
<tr><td><b>기술</b></td><td>긍정: 상승전환 확인·상승추세 유지 + RSI 72 이하 + (기준가 +8% 이내 또는 50일선 위 0~4%) · 부정: 하락추세 또는 종가 &lt; 최근 피벗 저점 · LLM은 근거가 있을 때만 한 단계 조정</td></tr>
<tr><td><b>재무</b></td><td>긍정: A·B등급(고평가가 성장으로 설명되지 않으면 LLM이 중립으로 조정 가능) · 부정: D등급 또는 FCF 적자 + 부채비율이 섹터 중앙값의 2배 초과</td></tr>
<tr><td><b>뉴스</b></td><td>긍정·부정은 출처가 있는 호재·악재가 있을 때만. 실적 일정이 가까운 것만으로는 부정이 아님</td></tr>
<tr><td><b>리스크</b></td><td>부정은 R1(이벤트성 테마 + RSI 75 초과 + 고평가), R2(종가가 손절가 +2% 이내), R3(미해소 이벤트 위험 + 7일 내 실적), R4(설명 안 되는 agent 간 모순) 중 하나 이상</td></tr>
<tr><td><b>판정</b></td><td>제외: 재무 D등급 · 기술 부정 · 리스크 부정 / 매수: 기술 긍정 + 재무 긍정 + 뉴스 부정 없음 / 관망: 나머지(기술·재무 N/A 포함) · ETF는 축소(기술 부정 또는 리스크 부정) / 확대(기술 긍정 + 뉴스·리스크 부정 없음) / 유지</td></tr>
</tbody></table></div>"""


def agents_section(as_of, dr):
    dec, an, sel = _load("decide", as_of), _load("analyze", as_of), _load("select", as_of)
    if not dec or not an:
        return ("<h2>🤖 멀티 agent 매수 판단</h2><p class=empty>오늘 agent 결과가 없습니다 (실행 실패 또는 비활성화). "
                "하단 로그를 확인하세요.</p>")
    cards = {c["id"]: c for c in an["cards"]}
    by = {}
    for d in dec["decisions"]:
        by.setdefault(d["decision"], []).append(d)
    etfs = [d for d in dec["decisions"] if d["kind"] == "etf"]
    stock = lambda k: [d for d in by.get(k, []) if d["kind"] == "stock"]
    cnt = " · ".join(f"{k} {len(stock(k))}" for k in ("매수", "관망", "제외"))
    models = sorted({m for x in (sel or {}).get("llm", {}).values() for m in x.get("models", [])}
                    | {m for x in an.get("llm", {}).values() for m in x.get("models", [])}
                    | {m for x in dec.get("llm", {}).values() if x for m in x.get("models", [])})
    summary = (f"<div class=card style='margin:12px 0'><b>🧭 오늘의 판단</b> <span class=sub>종목 {cnt} · "
               f"생성 {E(dec['generated'][:16].replace('T', ' '))} · {E(', '.join(models) or 'LLM 없음')}</span>"
               f"<div style='margin-top:6px'>{E(dec.get('market_summary') or '')}</div>"
               + (f"<div class=sub style='margin-top:6px'>고정 ETF: {E(an['portfolio_summary'])}</div>" if an.get("portfolio_summary") else "")
               + "</div>")
    watch = stock("관망")
    return f"""
<h2>🤖 멀티 agent 매수 판단</h2>
<p class="sub">테마·거래대금 agent가 고른 종목을 기술·재무·뉴스·포트폴리오·리스크 agent가 분석하고, 판정은 코드 규칙으로 정합니다. 조정자(LLM)는 판정을 바꾸지 않고 설명만 덧붙입니다. 숫자는 모두 코드가 계산한 값입니다.</p>
{summary}
<h3>📌 고정 ETF 5종</h3>
{_etf_table(etfs, cards, dr)}
<h3>✅ 매수 ({len(stock('매수'))}종목)</h3>
{_stock_table(_stock_rows(stock('매수'), cards, dr), "매수 조건을 만족하는 종목 없음")}
<details{' open' if len(watch) <= 6 else ''}><summary>⏸ 관망 ({len(watch)}종목)</summary>
{_stock_table(_stock_rows(watch, cards, dr), "해당 종목 없음")}</details>
<details><summary>⛔ 제외 ({len(stock('제외'))}종목)</summary>
{_stock_table(_stock_rows(stock('제외'), cards, dr), "해당 종목 없음")}</details>
<h3>🔥 선정 테마 (agent a)</h3>
{_theme_table(sel or {}, dr)}
<h3>💰 거래대금 상위 상승추세 (agent b)</h3>
{_volume_table(sel or {}, dr)}
<h3>판정 기준</h3>
{CRITERIA}
<p class="note">※ 규칙과 LLM 해석으로 기계적으로 만든 분석이며 투자 자문이 아닙니다. LLM 설명은 웹 검색 결과에 기반하므로 출처를 직접 확인하세요.</p>
"""


def render(as_of, dr):
    col = _load("collect", as_of)
    return sentiment_section(col, dr), agents_section(as_of, dr)


# ---------- /stock 단일 종목 페이지 ----------

def _kv_table(rows):
    """2열 표 (항목 | 내용)."""
    body = "".join(f"<tr><td><b>{E(k)}</b></td><td>{v}</td></tr>" for k, v in rows if v not in (None, ""))
    return f"<div class=tw><table class=crit><tbody>{body}</tbody></table></div>"


def _fmt(x, suf="", d=2):
    return "-" if x is None else f"{x:,.{d}f}{suf}"


def _verdict_badge(a):
    if not a:
        return _badge("N/A", "--muted")
    text, color = VERDICT.get(a.get("verdict"), ("-", "--muted"))
    adj = (f" <span class=sub>({VERDICT[a['adjusted_from']][0]}→조정: {E(a.get('adjust_reason', ''))})</span>"
           if a.get("adjusted_from") else "")
    return _badge(text, color) + adj


def _list(xs):
    return "<br>".join(E(x) for x in xs or []) or "-"


def _tech_detail(c, dr):
    t, tr, a = c["id"], c["trend"], c["analysis"].get("technical") or {}
    lv = c["levels"]
    lvl = " / ".join(f"{E(SCENARIO[k])}: 진입 {dr.fmt_px(t, v.get('entry'))} · 손절 {dr.fmt_px(t, v.get('stop'))}"
                     for k, v in lv.items() if k in SCENARIO)
    return _kv_table([
        ("판정", _verdict_badge(a) + f" <span class=sub>코드 기본 판정 {VERDICT[c['base']['technical']][0]}</span>"),
        ("추세 상태", dr.badge(tr["state"])),
        ("전환 기준가", f"{dr.fmt_px(t, tr['conf'])} (종가 기준 {_pct(tr['gap_from_conf'])})"),
        ("최근 피벗 저점", dr.fmt_px(t, tr["last_low"])),
        ("이동평균", f"50일 {dr.fmt_px(t, tr['ma50'])} (종가 {_pct(tr['above_ma50_pct'])}) · 200일 {dr.fmt_px(t, tr['ma200'])}"),
        ("모멘텀", f"RSI {_fmt(tr['rsi'], d=1)} · MACD 상승 {'예' if tr['macd_up'] else '아니오'} · 높은 저점 {'예' if tr['higher_low'] else '아니오'}"
                 f" · 고점 돌파 {'예' if tr['breakout'] else '아니오'}"),
        ("52주 고점 대비", _pct(tr["dist_52w_high"])),
        ("거래대금", f"20일 평균의 {_fmt(c['volume']['ratio_20d'])}배"),
        ("진입·손절 시나리오", lvl + f"<div class=sub>선택: {E(SCENARIO.get(a.get('scenario'), '-'))}</div>"),
        ("무효화 조건", E(a.get("invalidation", ""))),
        ("근거 (LLM)", _list(a.get("reasons"))),
    ])


def _fund_detail(c):
    f, a = c.get("fund") or {}, c["analysis"].get("fundamental") or {}
    med = f.get("sector_median") or {}
    names = [("pe", "PER", ""), ("fpe", "선행 PER", ""), ("pb", "PBR", ""), ("peg", "PEG", ""), ("roe", "ROE", "%"),
             ("opm", "영업이익률", "%"), ("fcfm", "FCF 마진", "%"), ("de", "부채비율", "배"),
             ("growth", "3년 매출성장 전망", "%"), ("dy", "배당수익률", "%")]
    rows = "".join(f"<tr><td>{n}</td><td class=num>{_fmt(f.get(k), u)}</td><td class=num>{_fmt(med.get(k), u)}</td></tr>"
                   for k, n, u in names)
    axes = " ".join(f"{k}{'✓' if v else '✗' if v is False else '–'}" for k, v in (f.get("axes") or {}).items())
    head = _kv_table([
        ("판정", _verdict_badge(a) + f" <span class=sub>코드 기본 판정 {VERDICT[c['base']['fundamental']][0]}</span>"),
        ("재무 등급", f"{_badge(f.get('grade', 'N/A'), '--trend')} <span class=sub>{E(axes)}"
                    f"{' · 금융업 기준' if f.get('financial') else ''}</span>"),
        ("섹터", f"{E(f.get('sector') or '-')} <span class=sub>(비교 표본 {f.get('sector_n', 0)}개, 3개 미만이면 비교 생략)</span>"),
        ("밸류에이션", E(a.get("valuation", "-"))),
        ("강점", _list(a.get("strengths"))), ("약점", _list(a.get("weaknesses"))),
    ])
    return head + ("<div class=tw style='margin-top:8px'><table><thead><tr><th>지표</th><th>값</th><th>섹터 중앙값</th></tr></thead>"
                   f"<tbody>{rows}</tbody></table></div>")


def _news_detail(c):
    a, ev = c["analysis"].get("news") or {}, c.get("events") or {}
    rows = "".join(f"<tr><td>{E(e['date'])}</td><td>{E(e['type'])}</td><td style='white-space:normal'>{_link(e['url'], e['title'])}</td>"
                   f"<td>{E(e['impact'])}</td></tr>" for e in a.get("events") or [])
    disc = "".join(f"<tr><td>{E(x['date'])}</td><td style='white-space:normal'>{E(x['title'])}</td></tr>"
                   for x in ev.get("disclosures") or [])
    out = _kv_table([
        ("판정", _verdict_badge(a)),
        ("실적 발표일", f"{E(ev.get('earnings') or '-')}" + (f" <span class=sub>({ev['earnings_in_days']:+d}일)</span>"
                                                          if ev.get("earnings_in_days") is not None else "")),
        ("배당락일", E(ev.get("ex_dividend") or "-")),
        ("핵심 위험", E(a.get("key_risk") or "-")),
        ("근거 (LLM)", _list(a.get("reasons"))),
    ])
    if rows:
        out += ("<div class=tw style='margin-top:8px'><table><thead><tr><th>날짜</th><th>유형</th><th>뉴스·공시 (출처 확인)</th>"
                f"<th>영향</th></tr></thead><tbody>{rows}</tbody></table></div>")
    if disc:
        out += ("<div class=tw style='margin-top:8px'><table><thead><tr><th>날짜</th><th>최근 14일 공시 (네이버, 코드 수집)</th></tr></thead>"
                f"<tbody>{disc}</tbody></table></div>")
    return out


def _port_detail(c):
    a, e = c["analysis"].get("portfolio") or {}, c["etf"]
    from collect.config import FIXED_ETFS
    rows = "".join(f"<tr><td>{E(n)}</td><td class=num>{_fmt(e['overlap'].get(s), '%')}</td>"
                   f"<td class=num>{_fmt(e['corr_60d'].get(s))}</td></tr>" for n, s in FIXED_ETFS if s != c["id"])
    head = _kv_table([
        ("판정 (표시만)", _badge(*VERDICT.get(a.get("verdict"), ("-", "--muted"))) if a.get("verdict") else
         (_badge(a["stance"], DECISION_COLOR.get(a["stance"], "--muted")) if a.get("stance") else "-")),
        ("분산 효과", E(a.get("diversification", "-"))), ("겹침", E(a.get("overlap_note", "-"))),
        ("근거 (LLM)", _list(a.get("reasons"))),
    ])
    return head + ("<div class=tw style='margin-top:8px'><table><thead><tr><th>고정 ETF</th><th>ETF 내 비중</th>"
                   f"<th>60일 수익률 상관</th></tr></thead><tbody>{rows}</tbody></table></div>")


def _risk_detail(d):
    r = d.get("risk") or {}
    return _kv_table([
        ("판정", _badge(*VERDICT.get(r.get("verdict"), ("-", "--muted")))),
        ("해당 조건", E(", ".join(RISK_KO.get(x, x) for x in r.get("triggers", [])) or "R1~R4 해당 없음")),
        ("R3·R4 근거", E(r.get("r34_reason") or "")),
        ("반론", _list(r.get("counterpoints"))),
        ("무효화 조건", E(r.get("invalidation", ""))),
        ("최악의 시나리오", E(r.get("worst_case", ""))),
    ])


def stock_page(as_of, A, D, log, dr):
    from collect import prices
    c, d = A["cards"][0], D["decisions"][0]
    cards = {c["id"]: c}
    t = c["id"]
    # 가격 카드: 최근 약 1개월
    try:
        rows, _ = prices.history(t)
        series = [(r[0].isoformat(), r[1]) for r in rows[-23:]]
    except Exception:
        series = []
    price_card = ""
    if len(series) >= 2:
        (d0, p0), (d1, p1) = series[-2], series[-1]
        chg = (p1 / p0 - 1) * 100
        col = "--rise" if chg > 0 else "--fall" if chg < 0 else "--muted"
        price_card = (f"<div class='card mk'><div class=ct><b>종가</b><span class=sub>{d1[5:]}</span></div>"
                      f"<div class=mkp>{dr.fmt_px(t, p1)}</div><div style='color:var({col})'>{chg:+.2f}% (전일 {dr.fmt_px(t, p0)})</div>"
                      f"{dr._spark([v for _, v in series])}<div class=sub>1개월 {(p1 / series[0][1] - 1) * 100:+.1f}%</div></div>")
    co = d.get("coordinator") or {}
    dec_card = (f"<div class=card><div class=ct><b>최종 판정</b><span class=sub>코드 규칙</span></div>"
                f"<div style='margin:8px 0;font-size:20px'>{_badge(d['decision'], DECISION_COLOR[d['decision']])}</div>"
                f"<div class=sub>{E(', '.join(d['rule_reasons']))}</div>"
                f"<div style='margin-top:8px'>{E(co.get('summary', ''))}</div>"
                + ("<div class=aiflags style='margin-top:6px'>" + "".join(f"<span class=aiflag>확인: {E(x)}</span>" for x in co.get("checkpoints", [])) + "</div>"
                   if co.get("checkpoints") else "") + "</div>")
    table = (_etf_table([d], cards, dr) if c["kind"] == "etf"
             else _stock_table(_stock_rows([d], cards, dr), "분석 결과 없음"))
    models = sorted({m for x in list(A.get("llm", {}).values()) + list(D.get("llm", {}).values()) if x
                     for m in x.get("models", [])})
    col = analyze_latest(as_of)
    sections = [("📈 기술", _tech_detail(c, dr))]
    if c["kind"] == "stock":
        sections.append(("💵 재무", _fund_detail(c)))
    sections += [("📰 뉴스·이벤트", _news_detail(c)), ("🧺 포트폴리오 (고정 ETF 5종 기준)", _port_detail(c)),
                 ("🛡️ 리스크·검증", _risk_detail(d))]
    body = "".join(f"<h2>{h}</h2>{x}" for h, x in sections)
    return f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(c['name'])} 종목 분석 {as_of}</title>
<style>
{dr.CSS}
h1 a{{color:inherit;text-decoration:none}}.top{{display:grid;grid-template-columns:minmax(200px,260px) 1fr;gap:12px;margin-top:16px}}@media(max-width:700px){{.top{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>{dr.name_link(t, c['name'], c.get('exch'))} 종목 분석 · {as_of}</h1>
<div class="sub">{E(t)} · {'ETF' if c['kind'] == 'etf' else '주식'} · 데이터 기준 {E(c['price']['date'])} 종가 · 생성 {E(D['generated'][:16].replace('T', ' '))} · {E(', '.join(models) or 'LLM 없음')}</div>
<div class="top">{price_card}{dec_card}</div>
<h2>agent별 판정</h2>
{table}
{body}
<h2>시장 심리</h2>
{sentiment_section(col, dr)}
<h2>판정 기준</h2>
{CRITERIA}
<footer>/stock 단일 종목 분석 · 숫자는 코드가 계산하고 LLM은 해석만 합니다 · 규칙과 LLM 해석으로 기계적으로 만든 분석이며 투자 자문이 아닙니다.<br>
{'<br>'.join(E(x) for x in log if '토큰' not in x)}</footer>
</main></body></html>"""


def analyze_latest(as_of):
    from . import analyze
    return analyze.latest_collect(as_of)
