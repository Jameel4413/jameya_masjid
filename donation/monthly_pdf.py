"""
Monthly / annual financial statement - A4 layout.

Ye module sirf *layout* sambhalta hai (ORM ko haath nahi lagata). views.export_monthly_pdf
database se data nikaal kar plain dict/list ki shakal mein `render_monthly_pdf(ctx, background_cb)`
ko deta hai.

Mukhya khubiyan
---------------
* Page hamesha A4 (595 x 842 pt) - ab content ke hisab se page lamba nahi hota.
* Mahana report hamesha single page. Saalana report hamesha mahine-ba-mahine (summary + har mahine ka banner/subtotal) aur multi-page.
* Income aur Expense ab ek hi "merged ledger" mein hain:
      income  ->  us ke baad ke expenses  ->  (agli income)  -> ...
  har row par running "Balance" (bacha hua amount) update hota hai; har income-group ki
  aakhri row ka balance highlight hota hai (yani us income aur us ke expenses ke baad ka bacha hua).
* Font size khud-ba-khud itna bara chuna jata hai jitna ek A4 page mein poora aa jaye.
  Agar data itna zyada ho ke minimum readable size par bhi single page mein na aaye
  (aksar saalana report) to text chhota karne ke bajaye agla A4 page shuru ho jata hai.
* Poori A4 chorai istemal hoti hai (koi khali side nahi); imam / lease ka block bhi
  lease na ho to poori chorai le leta hai.
"""
import html
import os

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import (
    BaseDocTemplate, Flowable, Frame, Image as RLImage, KeepInFrame, KeepTogether, PageTemplate, Spacer, Table, TableStyle,
)

from .urdu_pdf import Paragraph

PAGE_W, PAGE_H = A4
CONTENT_W = 535                      # A4 width (595.3) minus ~30pt margin each side
MARGIN_TOP = 30
MARGIN_BOTTOM = 42                   # footer line / page number background ke liye jagah
FRAME_H = PAGE_H - MARGIN_TOP - MARGIN_BOTTOM
BOTTOM_MIN = 4.4                     # imam/lease sections ka sab se chhota font
BOTTOM_MAX = 7.5                     # aur sab se bara
ANNUAL_FS_URDU = 6.5                 # multi-page saalana report ka font (aaram se parhne wala)
ANNUAL_FS_EN = 7.4
LEDGER_PREF_MIN = 5.0                # roomy bottom ke liye ledger ka font is se neeche nahi ghataya jata
BOTTOM_PREF_MIN = 4.8                # roomy format ke liye bottom font is se neeche nahi ghataya jata
BOTTOM_TIERS = 3                     # imam/lease ke roop: 0 roomy, 1 compact, 2 sab se tight
FIT_SAFETY = 3                       # pt - rounding ki wajah se page ke kinare par na chipke

# (font size, row padding) - bara se chhota. Urdu mein asal glyph size ~1.55x hota hai
# (urdu_pdf.SIZE_FACTOR), is liye 5.6 bhi ~8.7pt Nastaleeq ke barabar hai.
def _levels(max_fs, min_fs, compact_below, max_pad=3.2, min_pad=0.8):
    """Bare se chhote font tak ka fine-grained list: (font size, row padding, compact_header)."""
    out, fs = [], max_fs
    while fs >= min_fs - 1e-9:
        t = (fs - min_fs) / (max_fs - min_fs) if max_fs > min_fs else 0
        out.append((round(fs, 2), round(min_pad + (max_pad - min_pad) * t, 2), fs <= compact_below))
        fs -= 0.1
    return out


# Urdu mein asal glyph size ~1.55x hota hai (urdu_pdf.SIZE_FACTOR): 5.6 ~ 8.7pt Nastaleeq.
def _extend_levels(levels, min_fs, step=0.1, pad_from=None, pad_to=0.3):
    """Aakhri (sab se chhote) level ke neeche bhi chhote levels - sirf tab kaam aate hain jab bohat zyada
    entries hon. Font aur row-padding dono thore thore kam hote hain; pehle ke levels bilkul wese hi rehte hain."""
    last_fs, last_pad, compact = levels[-1]
    pad_from = last_pad if pad_from is None else pad_from
    n = max(1, round((last_fs - min_fs) / step))
    out = list(levels)
    for k in range(1, n + 1):
        t = k / n
        out.append((round(last_fs - k * step, 2), round(pad_from + (pad_to - pad_from) * t, 2), True))
    return out


# Urdu mein asal glyph size ~1.55x hota hai (urdu_pdf.SIZE_FACTOR): 5.6 ~ 8.7pt Nastaleeq.
LEVELS_URDU = _extend_levels(_levels(8.5, 5.6, 6.3), 4.0)
LEVELS_EN = _extend_levels(_levels(9.0, 6.4, 6.8), 4.8)

# ---- colours -------------------------------------------------------------
EMERALD = "#044e3a"
EMERALD_DARK = "#022c22"
EMERALD_MID = "#065f46"
GOLD = "#c59b27"
GOLD_LIGHT = "#fef08a"
RED_DARK = "#991b1b"
RED_DEEPER = "#7f1d1d"
INK = "#0f172a"


def _c(hex_):
    return colors.HexColor(hex_)


def esc(value):
    return html.escape("" if value is None else str(value), quote=False)


def money(value):
    return f"{value:,.0f}"


def _ps(name, font, size, color, align=0, leading=None):
    return ParagraphStyle(
        name, fontName=font, fontSize=size, leading=leading or round(size * 1.25, 2),
        textColor=_c(color) if isinstance(color, str) else color, alignment=align,
    )


class _Card(Flowable):
    """Lease ka rounded 'card' (original 3D look)."""

    def __init__(self, content, width):
        super().__init__()
        self.content, self.width, self.height = content, width, 0

    def wrap(self, aw, ah):
        _, h = self.content.wrap(self.width - 6, ah)
        self.height = h + 6
        return self.width, self.height

    def draw(self):
        c, w, h, r = self.canv, self.width, self.height, 5.0
        c.setFillColor(_c("#cbd5e1"))
        c.roundRect(2.5, -2.5, w - 2.5, h - 2.5, r, fill=1, stroke=0)
        c.setFillColor(_c("#fffdf5"))
        c.setStrokeColor(_c("#047857"))
        c.setLineWidth(1.0)
        c.roundRect(0, 0, w - 2.5, h - 2.5, r, fill=1, stroke=1)
        self.content.drawOn(c, 1.5, 1.5)


# ==========================================================================
#  Header (fixed size)
# ==========================================================================
def _build_header(ctx, compact=False):
    f, shape = ctx['fonts'], ctx['shape']
    is_urdu = ctx['is_urdu']
    font_bism, font_bold = f['bism'], f['bold']
    ur_font = f.get('urdu') or font_bism
    story = []

    p_arabic = Paragraph(shape("بِسْمِ اللهِ الرَّحْمٰنِ الرَّحِيْمِ", True),
                         _ps('bismA', font_bism, 13 if compact else 15, "#fde047", 1, 14 if compact else 17))
    p_tarjuma = Paragraph(shape("اللہ کے نام سے شروع جو بڑا مہربان نہایت رحم والا ہے", True),
                          _ps('bismT', ur_font, 8.5 if compact else 9.5, "#ffffff", 1, 10 if compact else 11))
    p_hadees = Paragraph("<b>%s</b>" % shape("بے شک جو امانت دار نہیں اس کا کوئی دین نہیں۔", True),
                         _ps('hadees', ur_font, 7.5 if compact else 8.5, "#7f1d1d", 1, 9 if compact else 10))

    hadees_box = Table([[p_hadees]], colWidths=[230])
    hadees_box.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), _c("#fde047")),
        ('BOX', (0, 0), (-1, -1), 2.0, _c(EMERALD)),
        ('BOX', (0, 0), (-1, -1), 0.8, _c(GOLD)),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 1 if compact else 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 1 if compact else 2),
    ]))

    side_w = 90
    center_w = CONTENT_W - 2 * side_w
    center = Table([[[p_arabic, Spacer(1, 1), p_tarjuma]], [hadees_box]], colWidths=[center_w])
    center.setStyle(TableStyle([
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))

    def _img(path, h):
        """Image ko header ki poori height (h) par laata hai.

        PNG ke aas-paas ki transparent patti (jo khali jagah bana rahi thi) pehle trim
        ki jati hai, taake gumbad / kaaba green section ke upar, neeche aur bahar wali
        side ke border se chipak jayein.
        """
        if path and os.path.exists(path):
            try:
                from io import BytesIO
                from PIL import Image as PILImage
                im = PILImage.open(path).convert('RGBA')
                w0, h0 = im.size
                mask = im.getchannel('A').point(lambda v: 255 if v > 128 else 0)
                cols = list(mask.resize((w0, 1), PILImage.BOX).getdata())
                rows = list(mask.resize((1, h0), PILImage.BOX).getdata())
                thr = 255 * 0.02          # 2% se kam opaque column/row = stray pixels, ignore
                xs = [i for i, v in enumerate(cols) if v > thr]
                ys = [i for i, v in enumerate(rows) if v > thr]
                if xs and ys:
                    im = im.crop((xs[0], ys[0], xs[-1] + 1, ys[-1] + 1))
                iw, ih = im.size
                target_px = 480           # ~450 dpi at 75pt tall - print ke liye kaafi, file halki
                if ih > target_px:
                    im = im.resize((max(1, round(iw * target_px / ih)), target_px), PILImage.LANCZOS)
                    iw, ih = im.size
                buf = BytesIO()
                im.save(buf, 'PNG')
                buf.seek(0)
                return RLImage(buf, width=h * iw / ih, height=h)
            except Exception:
                pass
        return ""

    # Header row ki height wahi jo beech wale block ko chahiye (kam az kam purani fixed height).
    # Images isi poori height ko bharti hain.
    _, center_h = center.wrap(center_w, 10000)
    row_h = max(center_h + 2, 50 if compact else 68)

    box = Table([[_img(ctx.get('gumbad_path'), row_h), center, _img(ctx.get('kaaba_path'), row_h)]],
                colWidths=[side_w, center_w, side_w], rowHeights=[row_h])
    box.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), _c(EMERALD_DARK)),
        ('BOX', (0, 0), (-1, -1), 2.2, _c(GOLD)),
        ('LINEABOVE', (0, 0), (-1, -1), 1.0, _c(GOLD_LIGHT)),
        ('LINEBELOW', (0, 0), (-1, -1), 1.0, _c(GOLD_LIGHT)),
        ('ALIGN', (0, 0), (0, 0), 'LEFT'), ('ALIGN', (1, 0), (1, 0), 'CENTER'), ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        # zero padding: images bahar wali side, upar aur neeche border ko touch karein
        ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ('LEFTPADDING', (0, 0), (0, 0), 0), ('RIGHTPADDING', (2, 0), (2, 0), 0),
    ]))
    story += [box, Spacer(1, 3)]

    # ---- period banner
    name = ctx['month_name']
    if ctx['is_annual']:
        text = f"سالانہ مالیاتی گوشوارہ برائے {name}" if is_urdu else f"ANNUAL FINANCIAL STATEMENT — {name.upper()}"
    else:
        text = f"ماہانہ مالیاتی گوشوارہ برائے {name}" if is_urdu else f"MONTHLY FINANCIAL STATEMENT — {name.upper()}"
    banner = Table([[Paragraph("<b>%s</b>" % esc(shape(text, is_urdu)),
                               _ps('banner', font_bold, 10.5 if is_urdu else 10.0, GOLD_LIGHT, 1, 13))]],
                   colWidths=[CONTENT_W])
    banner.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), _c("#044e3a")),
        ('BOX', (0, 0), (-1, -1), 1.2, _c(GOLD)),
        ('LINEABOVE', (0, 0), (-1, -1), 0.6, _c(GOLD_LIGHT)), ('LINEBELOW', (0, 0), (-1, -1), 0.6, _c(GOLD_LIGHT)),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 1.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5),
    ]))
    story += [banner, Spacer(1, 3)]

    # ---- summary cards
    net = ctx['net_balance']
    t_style = _ps('cardT', font_bold, 9.0, "#ffffff", 1, 11)
    v = lambda nm, col: _ps(nm, font_bold, 11.5, col, 1, 14)
    summary = Table([
        [Paragraph(esc(shape("کل آمدنی" if is_urdu else "TOTAL INCOME", is_urdu)), t_style),
         Paragraph(esc(shape("کل اخراجات" if is_urdu else "TOTAL EXPENSE", is_urdu)), t_style),
         Paragraph(esc(shape("ماہانہ بقایا بیلنس" if is_urdu else "NET BALANCE", is_urdu)), t_style)],
        [Paragraph(f"RS {money(ctx['total_income'])}", v('cvi', GOLD_LIGHT)),
         Paragraph(f"RS {money(ctx['total_expense'])}", v('cve', "#fee2e2")),
         Paragraph(f"RS {money(net)}", v('cvn', "#e0f2fe" if net >= 0 else "#fee2e2"))],
    ], colWidths=[178, 178, 179])
    summary.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, 1), _c(EMERALD)),
        ('BACKGROUND', (1, 0), (1, 1), _c(RED_DARK)),
        ('BACKGROUND', (2, 0), (2, 1), _c("#0369a1") if net >= 0 else _c(RED_DARK)),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOX', (0, 0), (0, -1), 1.2, _c(GOLD)), ('BOX', (1, 0), (1, -1), 1.2, _c("#b71c1c")),
        ('BOX', (2, 0), (2, -1), 1.2, _c("#0284c7")),
        ('LINEBELOW', (0, 0), (-1, 0), 0.8, _c(GOLD_LIGHT)),
        ('TOPPADDING', (0, 0), (-1, -1), 1.5 if compact else 2.5), ('BOTTOMPADDING', (0, 0), (-1, -1), 1.5 if compact else 2.5),
    ]))
    story += [summary, Spacer(1, 3 if compact else 4)]
    return story


# ==========================================================================
#  Merged ledger:  income -> its expenses -> (next income) ...
# ==========================================================================
URDU_MONTHS = {1: 'جنوری', 2: 'فروری', 3: 'مارچ', 4: 'اپریل', 5: 'مئی', 6: 'جون',
               7: 'جولائی', 8: 'اگست', 9: 'ستمبر', 10: 'اکتوبر', 11: 'نومبر', 12: 'دسمبر'}
EN_MONTHS = {1: 'January', 2: 'February', 3: 'March', 4: 'April', 5: 'May', 6: 'June',
             7: 'July', 8: 'August', 9: 'September', 10: 'October', 11: 'November', 12: 'December'}


def month_label(ctx, y, m):
    return "%s %d" % ((URDU_MONTHS if ctx['is_urdu'] else EN_MONTHS)[m], y)


def split_by_month(income_items, expense_items):
    """Saalana report: [(year, month, income_items, expense_items), ...] - sirf wo mahine jin mein entries hain."""
    ym = lambda it: (it['date'].year, it['date'].month)
    keys = sorted({ym(i) for i in income_items} | {ym(e) for e in expense_items})
    return [(y, m, [i for i in income_items if ym(i) == (y, m)], [e for e in expense_items if ym(e) == (y, m)])
            for y, m in keys]


def group_ledger(income_items, expense_items):
    """Har income ke saath wo expenses jo us ke baad (agli income se pehle) hue."""
    incs = sorted(income_items, key=lambda x: x['date'])
    exps = sorted(expense_items, key=lambda x: x['date'])
    groups, ei = [], 0
    lead = []
    while ei < len(exps) and (not incs or exps[ei]['date'] < incs[0]['date']):
        lead.append(exps[ei])
        ei += 1
    if lead:
        groups.append({'income': None, 'expenses': lead})
    for i, inc in enumerate(incs):
        nxt = incs[i + 1]['date'] if i + 1 < len(incs) else None
        g = {'income': inc, 'expenses': []}
        while ei < len(exps) and (nxt is None or exps[ei]['date'] < nxt):
            g['expenses'].append(exps[ei])
            ei += 1
        groups.append(g)
    return groups


def _build_ledger(ctx, fs, pad):
    is_urdu, shape, f = ctx['is_urdu'], ctx['shape'], ctx['fonts']
    font_bold = f['bold']
    lead = round(fs * 1.25, 2)
    L = lambda ur, en: ur if is_urdu else en

    # column widths - amount columns amount ki lambai se, baaqi mein taqseem
    max_amt = max([abs(ctx['total_income']), abs(ctx['total_expense']), abs(ctx['net_balance'])] +
                  [abs(i['amount']) for i in ctx['income_items']] +
                  [abs(i['amount']) for i in ctx['expense_items']] + [0])
    amt_w = max(52, stringWidth("-" + money(max_amt), font_bold, fs + 0.5) + 8)
    hdr_w = stringWidth("00-Mmm-0000", font_bold, fs) + 9
    date_w = max(54, hdr_w)
    bal_w = amt_w + 6
    rest = CONTENT_W - date_w - amt_w * 2 - bal_w
    src_w = round(rest * 0.30)
    det_w = rest - src_w
    widths = [date_w, src_w, det_w, amt_w, amt_w, bal_w]

    txt = _ps('lg_t', font_bold, fs, INK, 0, lead)
    txt_inc = _ps('lg_ti', font_bold, fs, "#064e3b", 0, lead)
    a_inc = _ps('lg_ai', font_bold, fs, "#15803d", 2, lead)
    a_exp = _ps('lg_ae', font_bold, fs, "#b91c1c", 2, lead)
    a_bal = _ps('lg_ab', font_bold, fs, "#0c4a6e", 2, lead)
    a_bal_neg = _ps('lg_an', font_bold, fs, "#b91c1c", 2, lead)
    hdr = _ps('lg_h', font_bold, fs + 0.5, "#ffffff", 0, round((fs + 0.5) * 1.25, 2))
    hdr_r = _ps('lg_hr', font_bold, fs + 0.5, "#ffffff", 2, round((fs + 0.5) * 1.25, 2))
    title = _ps('lg_title', font_bold, fs + 1.5, GOLD_LIGHT, 1, round((fs + 1.5) * 1.25, 2))
    tot_l = _ps('lg_tl', font_bold, fs + 0.5, "#ffffff", 0, round((fs + 0.5) * 1.25, 2))
    tot_i = _ps('lg_ti2', font_bold, fs + 0.5, GOLD_LIGHT, 2, round((fs + 0.5) * 1.25, 2))
    tot_e = _ps('lg_te', font_bold, fs + 0.5, "#fee2e2", 2, round((fs + 0.5) * 1.25, 2))
    tot_b = _ps('lg_tb', font_bold, fs + 0.5, "#e0f2fe", 2, round((fs + 0.5) * 1.25, 2))

    P = lambda t, s: Paragraph(t, s)
    S = lambda t, s: Paragraph(esc(shape(t, is_urdu)), s)
    fmt_date = lambda d: d.strftime('%d-%b-%Y')

    rows = [
        [Paragraph("<b>%s</b>" % esc(shape(L("آمدنی و اخراجات کا مکمل گوشوارہ (روپے)",
                                                "INCOME & EXPENSE LEDGER (PKR)"), is_urdu)), title),
         "", "", "", "", ""],
        [S(L("تاریخ", "Date"), hdr), S(L("ذریعہ / قسم", "Source / Category"), hdr),
         S(L("تفصیل / نوٹس", "Details / Notes"), hdr), S(L("آمدنی", "Income"), hdr_r),
         S(L("اخراجات", "Expense"), hdr_r), S(L("بقایا", "Balance"), hdr_r)],
    ]
    style = [
        ('FONTSIZE', (0, 0), (-1, -1), 1), ('LEADING', (0, 0), (-1, -1), 1),   # khali cells row ko lamba na karein
        ('SPAN', (0, 0), (-1, 0)),
        ('BACKGROUND', (0, 0), (-1, 0), _c(EMERALD)),
        ('BACKGROUND', (0, 1), (-1, 1), _c(EMERALD_MID)),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 1), (-1, -1), 0.4, _c("#94a3b8")),
        ('BOX', (0, 0), (-1, -1), 1.2, _c(EMERALD)),
        ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    ]

    annual = bool(ctx.get('is_annual'))
    periods = (split_by_month(ctx['income_items'], ctx['expense_items']) if annual
               else [(None, None, ctx['income_items'], ctx['expense_items'])])
    ban = _ps('lg_ban', font_bold, fs + 1.0, "#ffffff", 1, round((fs + 1.0) * 1.25, 2))
    sub_l = _ps('lg_sl', font_bold, fs + 0.3, "#78350f", 0, round((fs + 0.3) * 1.25, 2))
    sub_i = _ps('lg_si', font_bold, fs + 0.3, "#15803d", 2, round((fs + 0.3) * 1.25, 2))
    sub_e = _ps('lg_se', font_bold, fs + 0.3, "#b91c1c", 2, round((fs + 0.3) * 1.25, 2))
    sub_b = _ps('lg_sb', font_bold, fs + 0.3, "#0c4a6e", 2, round((fs + 0.3) * 1.25, 2))

    balance = 0
    groups = []
    for (py, pm, inc_l, exp_l) in periods:
        if annual:
            # ---- mahine ka banner (opening balance ke saath)
            b_i = len(rows)
            lbl = month_label(ctx, py, pm)
            rows.append([Paragraph("<b>%s</b>    <font color='#fef08a'>%s <b>RS %s</b></font>" % (
                esc(shape(lbl, is_urdu)), esc(shape(L("ابتدائی بقایا:", "Opening:"), is_urdu)), money(balance)), ban),
                "", "", "", "", ""])
            style += [('SPAN', (0, b_i), (-1, b_i)), ('BACKGROUND', (0, b_i), (-1, b_i), _c("#0f766e")),
                      ('LINEABOVE', (0, b_i), (-1, b_i), 1.4, _c(GOLD)), ('LINEBELOW', (0, b_i), (-1, b_i), 0.8, _c(GOLD)),
                      ('NOSPLIT', (0, b_i), (-1, b_i + 1))]       # banner akela page ke neeche na reh jaye
            data_start = len(rows)
        else:
            data_start = 2
        m_inc = sum(i['amount'] for i in inc_l)
        m_exp = sum(e['amount'] for e in exp_l)
        m_groups = group_ledger(inc_l, exp_l)
        groups += m_groups
        for g in m_groups:
            first_row_of_group = len(rows)
            if g['income'] is not None:
                it = g['income']
                balance += it['amount']
                rows.append([P(fmt_date(it['date']), txt_inc), S(it['source'], txt_inc), S(it['notes'], txt_inc),
                             P(money(it['amount']), a_inc), "", P(money(balance), a_bal_neg if balance < 0 else a_bal)])
                style.append(('BACKGROUND', (0, len(rows) - 1), (-1, len(rows) - 1), _c("#d1fae5")))
            for k, ex in enumerate(g['expenses']):
                balance -= ex['amount']
                rows.append([P(fmt_date(ex['date']), txt), S(ex['category'], txt), S(ex['description'], txt),
                             "", P(money(ex['amount']), a_exp), P(money(balance), a_bal_neg if balance < 0 else a_bal)])
                style.append(('BACKGROUND', (0, len(rows) - 1), (-1, len(rows) - 1),
                              _c("#ffffff") if k % 2 == 0 else _c("#fef2f2")))
            last = len(rows) - 1
            # is group ka "baqi" (income + us ke expenses ke baad) - balance cell highlight
            style.append(('BACKGROUND', (5, last), (5, last), _c("#fef9c3")))
            style.append(('LINEBELOW', (0, last), (-1, last), 1.0, _c(EMERALD)))
            if first_row_of_group > data_start:
                style.append(('LINEABOVE', (0, first_row_of_group), (-1, first_row_of_group), 1.0, _c(EMERALD)))
        if annual:
            # ---- mahine ka subtotal: is mahine ki aamdani / ikhrajat / mahine ke aakhir ka balance
            t_i = len(rows)
            rows.append([Paragraph("<b>%s</b>" % esc(shape(L("مجموعہ ", "Total ") + lbl, is_urdu)), sub_l), "", "",
                         P(money(m_inc), sub_i), P(money(m_exp), sub_e), P(money(balance), sub_b)])
            style += [('SPAN', (0, t_i), (2, t_i)), ('BACKGROUND', (0, t_i), (-1, t_i), _c("#fde68a")),
                      ('LINEABOVE', (0, t_i), (-1, t_i), 1.0, _c(GOLD)), ('LINEBELOW', (0, t_i), (-1, t_i), 1.6, _c(GOLD)),
                      ('NOSPLIT', (0, t_i - 1), (-1, t_i))]       # subtotal akela agle page par na jaye

    if not groups:
        rows.append([S(L("اس عرصے میں کوئی آمدنی یا اخراجات درج نہیں۔", "No income or expenses recorded for this period."), txt),
                     "", "", "", "", ""])
        style.append(('SPAN', (0, 2), (-1, 2)))
    else:
        rows.append([P("<b>%s</b>" % esc(shape(L("کل مجموعہ / بقایا بیلنس", "GRAND TOTAL / NET BALANCE"), is_urdu)), tot_l),
                     "", "", P(money(ctx['total_income']), tot_i), P(money(ctx['total_expense']), tot_e),
                     P(money(ctx['net_balance']), tot_b)])
        style += [('SPAN', (0, -1), (2, -1)), ('BACKGROUND', (0, -1), (-1, -1), _c(EMERALD)),
                  ('LINEABOVE', (0, -1), (-1, -1), 1.2, _c(GOLD))]

    tbl = Table(rows, colWidths=widths, repeatRows=2)
    tbl.setStyle(TableStyle(style))
    return tbl


# ==========================================================================
#  Imam salary + land lease (bottom block)
# ==========================================================================
def _build_imam(ctx, fs, pad, width, tier=0, split=False, inst_extra=0.0):
    is_urdu, shape, f = ctx['is_urdu'], ctx['shape'], ctx['fonts']
    fb = f['bold']
    lead = round(fs * 1.25, 2)
    L = lambda ur, en: ur if is_urdu else en
    S = lambda t, s: Paragraph(esc(shape(t, is_urdu)), s)

    title = _ps('im_title', fb, fs + 1.5, GOLD_LIGHT, 1, round((fs + 1.5) * 1.25, 2))
    cell = _ps('im_c', fb, fs, INK, 0, lead)
    hdr = _ps('im_h', fb, fs + 0.3, "#ffffff", 0, round((fs + 0.3) * 1.25, 2))
    amt = _ps('im_a', fb, fs, "#1b5e20", 2, lead)
    name_st = _ps('im_n', fb, fs + 0.5, "#ffffff", 0, round((fs + 0.5) * 1.25, 2))
    w1 = round(width * 0.33)
    w3 = round(width * 0.33)
    widths = [w1, width - w1 - w3, w3]

    recs = ctx['imams']
    inst_rows = []                                       # qiston wali rows (extra jagah inhi ko di jati hai)
    title_txt = L("امام کی تنخواہ کا ریکارڈ", "IMAM SALARY RECORD")
    merge_title = tier >= 2 and len(recs) == 1          # sab se tight: title aur imam ka naam ek hi row mein
    style = [
        ('FONTSIZE', (0, 0), (-1, -1), 1), ('LEADING', (0, 0), (-1, -1), 1),   # khali cells row ko lamba na karein
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOX', (0, 0), (-1, -1), 1.2, _c(EMERALD)),
        ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    ]
    if merge_title:
        rows = []
        style.append(('GRID', (0, 0), (-1, -1), 0.4, _c(EMERALD)))
    else:
        rows = [[Paragraph("<b>%s</b>" % esc(shape(title_txt, is_urdu)), title), "", ""]]
        style += [('SPAN', (0, 0), (-1, 0)), ('BACKGROUND', (0, 0), (-1, 0), _c(EMERALD)),
                  ('GRID', (0, 1), (-1, -1), 0.4, _c(EMERALD))]
    if not recs:
        rows.append([S(L("اس عرصے کے لیے کوئی تنخواہ کا ریکارڈ نہیں۔", "No Imam salary records."), cell), "", ""])
        style += [('SPAN', (0, 1), (-1, 1)), ('BACKGROUND', (0, 1), (-1, 1), _c("#ffffff"))]
    for r in recs:
        i = len(rows)
        st_col = "#a7f3d0" if r['is_paid'] else "#fecaca"
        rec_name = ("%s  -  %s" % (r['name'], r['month_label'])) if r.get('month_label') else r['name']
        name_txt = ("%s  -  %s" % (title_txt, rec_name)) if merge_title else rec_name
        rows.append([Paragraph("<b>%s</b>" % esc(shape(name_txt, is_urdu)), name_st), "",
                     Paragraph("<b>%s</b>" % esc(shape(L("مکمل ادا", "PAID") if r['is_paid'] else L("بقایا", "PENDING"), is_urdu)),
                               _ps('im_s', fb, fs, st_col, 2, lead))])
        style += [('SPAN', (0, i), (1, i)), ('BACKGROUND', (0, i), (-1, i), _c(EMERALD_MID))]
        if tier == 0:
            rows.append([S(L("تاریخ", "Date"), hdr), S(L("اقساط / تفصیل", "Installment / Details"), hdr),
                         Paragraph(esc(shape(L("ادائیگی", "Paid (PKR)"), is_urdu)), _ps('im_hr', fb, fs + 0.3, "#ffffff", 2))])
            style.append(('BACKGROUND', (0, i + 1), (-1, i + 1), _c("#1f2937")))
        if r['installments'] and tier >= 2:
            # tight: saari qistein ek (wrap hone wali) row mein
            parts = []
            for ins in r['installments']:
                note = ins['note'] or ''
                parts.append("%s <font color='#1b5e20'><b>RS %s</b></font>%s" % (
                    ins['date'].strftime('%d-%b-%Y'), money(ins['amount']),
                    (" - " + esc(shape(note, is_urdu))) if note else ""))
            j = len(rows)
            inst_rows.append(j)
            rows.append([Paragraph("   |   ".join(parts), cell), "", ""])
            style += [('SPAN', (0, j), (-1, j)), ('BACKGROUND', (0, j), (-1, j), _c("#ffffff"))]
        elif r['installments']:
            for k, ins in enumerate(r['installments']):
                j = len(rows)
                inst_rows.append(j)
                rows.append([Paragraph(ins['date'].strftime('%d-%b-%Y'), cell),
                             S(ins['note'] or L("قسط کی ادائیگی", "Installment"), cell),
                             Paragraph(money(ins['amount']), amt)])
                style.append(('BACKGROUND', (0, j), (-1, j), _c("#ffffff") if k % 2 == 0 else _c("#f1f5f9")))
        else:
            j = len(rows)
            rows.append([S(L("کوئی قسط کی ادائیگی نہیں ہوئی", "No installments"), cell), "", ""])
            style += [('SPAN', (0, j), (-1, j)), ('BACKGROUND', (0, j), (-1, j), _c("#ffffff"))]
        bar = lambda col, al=0: _ps('im_bar', fb, fs + 0.3, col, al, round((fs + 0.3) * 1.25, 2))
        rem_m = "#a7f3d0" if r['month_remaining'] <= 0 else GOLD_LIGHT
        rem_y = "#a7f3d0" if r['yearly_remaining'] <= 0 else GOLD_LIGHT
        j = len(rows)
        rows.append([
            Paragraph("<b>%s: RS %s</b>" % (esc(shape(L("ماھانہ کل تنخواہ", "Monthly Salary"), is_urdu)), money(r['monthly_total'])), bar("#ffffff")),
            Paragraph("<b>%s: RS %s</b>" % (esc(shape(L("ماھانہ ادا شدہ", "Total Paid"), is_urdu)), money(r['total_paid'])), bar("#a7f3d0")),
            Paragraph("<b>%s: RS %s</b>" % (esc(shape(L("ماهانہ بقایا", "Month Remaining"), is_urdu)), money(r['month_remaining'])), bar(rem_m, 2)),
        ])
        rows.append([
            Paragraph("<b>%s: RS %s</b>" % (esc(shape(L("سالانہ کل تنخواہ", "Yearly Salary"), is_urdu)), money(r['yearly_total'])), bar("#ffffff")),
            "",
            Paragraph("<b>%s: RS %s</b>" % (esc(shape(L("سالانہ بقایا", "Year Remaining"), is_urdu)), money(r['yearly_remaining'])), bar(rem_y, 2)),
        ])
        style += [('BACKGROUND', (0, j), (-1, j), _c(EMERALD)), ('BACKGROUND', (0, j + 1), (-1, j + 1), _c(INK)),
                  ('SPAN', (0, j + 1), (1, j + 1)), ('NOSPLIT', (0, i), (-1, j + 1))]
    if inst_extra > 0:
        for j in inst_rows:
            style += [('TOPPADDING', (0, j), (-1, j), pad + inst_extra / 2.0), ('BOTTOMPADDING', (0, j), (-1, j), pad + inst_extra / 2.0)]
    tbl = Table(rows, colWidths=widths, repeatRows=1 if (split and not merge_title and recs) else 0)
    tbl.setStyle(TableStyle(style))
    tbl._inst_rows = inst_rows
    return tbl


def _build_lease_card(ctx, fs, width, pad=0.6):
    """Side ka lease card (original design) - font bottom_fs ke saath chhota/bara hota hai."""
    is_urdu, shape, fb = ctx['is_urdu'], ctx['shape'], ctx['fonts']['bold']
    fs = max(fs, 4.6)
    lead = round(fs * 1.2, 2)
    L = lambda ur, en: ur if is_urdu else en
    S = lambda t, st: Paragraph(esc(shape(t, is_urdu)), st)
    lbl = _ps('ls_l', fb, fs, "#065f46", 0, lead)
    val = _ps('ls_v', fb, fs, INK, 0, lead)
    hdr = _ps('ls_h', fb, fs + 0.6, "#ffffff", 1, round((fs + 0.6) * 1.2, 2))
    sub = _ps('ls_s', fb, fs, "#fde047", 1, lead)
    first = ctx['leases'][0]
    head = ("<b>%s</b><br/><font size='%.1f' color='#fef08a'><b>%s RS %s | %s RS %s</b></font>" % (
        esc(shape(L("زمین کا ٹھیکہ", "Zameen Ka Theka"), is_urdu)), fs,
        esc(shape(L("طے:", "Agreed:"), is_urdu)), money(first['total']),
        esc(shape(L("بقایا:", "Rem:"), is_urdu)), money(first['remaining'])))
    rows = [[Paragraph(head, hdr), ""]]
    blocks = []
    for l in ctx['leases']:
        status = L("مکمل ادا", "PAID") if l['is_paid'] else L("فعال ٹھیکہ", "ACTIVE")
        rem_col = "#15803d" if l['remaining'] <= 0 else "#dc2626"
        data = [
            (L("ٹھیکیدار:", "Tenant:"), "<b>%s</b>" % esc(shape(l['tenant'], is_urdu))),
            (L("رابطہ:", "Phone:"), "<font color='#1e40af'><b>%s</b></font>" % esc(l['phone'] or "-")),
            (L("رقبہ:", "Area:"), "<font color='#047857'><b>%s</b></font>" % esc(shape(l['area'], is_urdu))),
            (L("مدت:", "Period:"), "<font color='#334155'>%s</font>" % esc(l['duration'])),
            (L("کل رقم:", "Agreed:"), "<b>RS %s</b>" % money(l['total'])),
            (L("وصول شدہ:", "Received:"), "<font color='#15803d'><b>RS %s</b></font>" % money(l['received'])),
            (L("بقایا رقم:", "Remaining:"), "<font color='%s'><b>RS %s</b></font> (%s)" % (rem_col, money(l['remaining']), esc(shape(status, is_urdu)))),
        ]
        for k, v in data:
            rows.append([S(k, lbl), Paragraph(v, val)])
        sub_i = len(rows)
        rows.append([S(L("اقساط کا ریکارڈ", "INSTALLMENTS RECORD"), sub), ""])
        start = len(rows)
        if l['payments']:
            for p in l['payments']:
                note = esc(shape(p['note'], is_urdu)) if p['note'] else L("ٹھیکہ وصولی", "Lease Payment")
                rows.append([Paragraph("<font color='#047857'><b>%s</b></font>" % p['date'].strftime('%d-%b-%Y'), val),
                             Paragraph("<font color='#15803d'><b>+RS %s</b></font><br/><font color='#475569'>%s</font>" % (money(p['amount']), note), val)])
        else:
            rows.append([S(L("کوئی قسط موصول نہیں ہوئی", "No payments received"), val), ""])
        blocks.append((sub_i, start, len(rows) - 1))
    lw = round((width - 6) * 0.34)
    tbl = Table(rows, colWidths=[lw, width - 6 - lw])
    style = [
        ('FONTSIZE', (0, 0), (-1, -1), 1), ('LEADING', (0, 0), (-1, -1), 1),
        ('SPAN', (0, 0), (-1, 0)), ('BACKGROUND', (0, 0), (-1, 0), _c(EMERALD_DARK)),
        ('LINEBELOW', (0, 0), (-1, 0), 1.0, _c(GOLD)), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 1.5), ('RIGHTPADDING', (0, 0), (-1, -1), 1.5),
    ]
    for r_i in range(1, len(rows)):
        style.append(('BACKGROUND', (0, r_i), (-1, r_i), _c("#f8fafc") if r_i % 2 else _c("#ffffff")))
    for sub_i, start, end in blocks:
        style += [('BACKGROUND', (0, sub_i), (-1, sub_i), _c(EMERALD)),
                  ('BACKGROUND', (0, start), (-1, end), _c("#f0fdf4")),
                  ('GRID', (0, start), (-1, end), 0.3, _c("#a7f3d0"))]
    for idx, row in enumerate(rows):
        if len(row) > 1 and row[1] == "":
            style.append(('SPAN', (0, idx), (-1, idx)))
    tbl.setStyle(TableStyle(style))
    return _Card(tbl, width)


def _build_lease_compact(ctx, fs, width, tier, pad=0.5):
    """Lease card ka compact roop: ek row mein 2 cheezen (label + value), lambai bohat kam.
    tier 1: 4 rows ka grid + 'aqsaat' sub-header;  tier 2: 3 rows + sub-header nahi."""
    is_urdu, shape, fb = ctx['is_urdu'], ctx['shape'], ctx['fonts']['bold']
    fs = max(fs, 4.6)
    lead = round(fs * 1.2, 2)
    L = lambda ur, en: ur if is_urdu else en
    iw = width - 6
    cell = _ps('lc_c', fb, fs, INK, 0, lead)
    hdr = _ps('lc_h', fb, fs + 0.6, "#ffffff", 1, round((fs + 0.6) * 1.2, 2))
    sub = _ps('lc_s', fb, fs, "#fde047", 1, lead)
    first = ctx['leases'][0]
    head = ("<b>%s</b><br/><font size='%.1f' color='#fef08a'><b>%s RS %s | %s RS %s</b></font>" % (
        esc(shape(L("زمین کا ٹھیکہ", "Zameen Ka Theka"), is_urdu)), fs,
        esc(shape(L("طے:", "Agreed:"), is_urdu)), money(first['total']),
        esc(shape(L("بقایا:", "Rem:"), is_urdu)), money(first['remaining'])))
    rows = [[Paragraph(head, hdr), ""]]
    style = [
        ('FONTSIZE', (0, 0), (-1, -1), 1), ('LEADING', (0, 0), (-1, -1), 1),
        ('SPAN', (0, 0), (-1, 0)), ('BACKGROUND', (0, 0), (-1, 0), _c(EMERALD_DARK)),
        ('LINEBELOW', (0, 0), (-1, 0), 1.0, _c(GOLD)), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 1.5), ('RIGHTPADDING', (0, 0), (-1, -1), 1.5),
    ]

    def kv(label, value_markup):
        return Paragraph("<font color='#065f46'><b>%s</b></font> %s" % (esc(shape(label, is_urdu)), value_markup), cell)

    for l in ctx['leases']:
        status = L("مکمل ادا", "PAID") if l['is_paid'] else L("فعال ٹھیکہ", "ACTIVE")
        rem_col = "#15803d" if l['remaining'] <= 0 else "#dc2626"
        tenant = kv(L("ٹھیکیدار:", "Tenant:"), "<b>%s</b>" % esc(shape(l['tenant'], is_urdu)))
        phone = kv(L("رابطہ:", "Phone:"), "<font color='#1e40af'><b>%s</b></font>" % esc(l['phone'] or "-"))
        area = kv(L("رقبہ:", "Area:"), "<font color='#047857'><b>%s</b></font>" % esc(shape(l['area'], is_urdu)))
        period = kv(L("مدت:", "Period:"), "<font color='#334155'>%s</font>" % esc(l['duration']))
        total = kv(L("کل رقم:", "Agreed:"), "<b>RS %s</b>" % money(l['total']))
        recv = kv(L("وصول شدہ:", "Received:"), "<font color='#15803d'><b>RS %s</b></font>" % money(l['received']))
        rem = kv(L("بقایا رقم:", "Remaining:"), "<font color='%s'><b>RS %s</b></font> (%s)" % (
            rem_col, money(l['remaining']), esc(shape(status, is_urdu))))
        grid = [[tenant, phone], [area, period]]
        if tier == 1:
            grid += [[total, recv], [rem, ""]]
        else:
            grid += [[Paragraph("%s   %s   %s" % (
                "<font color='#065f46'><b>%s</b></font> <b>RS %s</b>" % (esc(shape(L("کل:", "Agreed:"), is_urdu)), money(l['total'])),
                "<font color='#065f46'><b>%s</b></font> <font color='#15803d'><b>RS %s</b></font>" % (esc(shape(L("وصول:", "Recd:"), is_urdu)), money(l['received'])),
                "<font color='#065f46'><b>%s</b></font> <font color='%s'><b>RS %s</b></font> (%s)" % (
                    esc(shape(L("بقایا:", "Rem:"), is_urdu)), rem_col, money(l['remaining']), esc(shape(status, is_urdu)))), cell), ""]]
        for row in grid:
            r_i = len(rows)
            rows.append(row)
            if row[1] == "":
                style.append(('SPAN', (0, r_i), (1, r_i)))
            style.append(('BACKGROUND', (0, r_i), (-1, r_i), _c("#f8fafc") if r_i % 2 else _c("#ffffff")))
        if tier == 1:
            s_i = len(rows)
            rows.append([Paragraph(esc(shape(L("اقساط کا ریکارڈ", "INSTALLMENTS RECORD"), is_urdu)), sub), ""])
            style += [('SPAN', (0, s_i), (1, s_i)), ('BACKGROUND', (0, s_i), (-1, s_i), _c(EMERALD))]
        start = len(rows)
        if l['payments']:
            for p in l['payments']:
                note = esc(shape(p['note'], is_urdu)) if p['note'] else L("ٹھیکہ وصولی", "Lease Payment")
                r_i = len(rows)
                rows.append([Paragraph("<font color='#047857'><b>%s</b></font>  <font color='#15803d'><b>+RS %s</b></font> - %s" % (
                    p['date'].strftime('%d-%b-%Y'), money(p['amount']), note), cell), ""])
                style.append(('SPAN', (0, r_i), (1, r_i)))
        else:
            rows.append([Paragraph(esc(shape(L("کوئی قسط موصول نہیں ہوئی", "No payments received"), is_urdu)), cell), ""])
            style.append(('SPAN', (0, len(rows) - 1), (1, len(rows) - 1)))
        style += [('BACKGROUND', (0, start), (-1, len(rows) - 1), _c("#f0fdf4")),
                  ('GRID', (0, start), (-1, len(rows) - 1), 0.3, _c("#a7f3d0"))]
    tbl = Table(rows, colWidths=[iw / 2.0, iw / 2.0])
    tbl.setStyle(TableStyle(style))
    return _Card(tbl, width)


# lease card ki chorai: tier 0 = purana tang card (160), compact tiers = zara chora lekin chhota card.
LEASE_CARD_W = {0: 160, 1: 205, 2: 205}


MAX_INST_STRETCH = 10.0        # pt - qiston ki har row ko extra jagah (padding) ki had
MAX_STRETCH_PER_ROW = 4.0   # pt - fit hone ke baad bachi jagah bharne ke liye har row mein itna hi izafa


def _nrows(fl):
    t = getattr(fl, 'content', fl)
    return max(1, len(getattr(t, '_cellvalues', [1])))


def _h(fl, w):
    return fl.wrap(w, 10 ** 7)[1]


def _build_bottom(ctx, fs, pad, tier=0, extra=0.0):
    """Imam salary (left) + lease card (right) ek hi line mein; lease na ho to imam poori chorai.
    tier 0 roomy, 1 compact, 2 sab se tight (entries bohat ziada hon to).

    extra: fit hone ke baad page par bachi hui jagah (pt). Imam aur lease dono blocks ko ek hi height
    (lambe wale + extra) tak phailaya jata hai - row padding barha kar - taake neeche khali jagah na bache
    aur dono sections barabar hon."""
    def cap(x, n):                                       # har row mein zyada se zyada MAX_STRETCH_PER_ROW
        return max(0.0, min(x, MAX_STRETCH_PER_ROW * n))

    if ctx['leases']:
        gap, card_w = 10, LEASE_CARD_W.get(tier, 205)
        imam_w = CONTENT_W - gap - card_w
        mk_imam = lambda pd, ie=0.0: _build_imam(ctx, fs, pd, imam_w, tier, inst_extra=ie)
        base_c = 0.6 if tier == 0 else 0.5
        mk_card = (lambda pd: _build_lease_card(ctx, fs, card_w, pd)) if tier == 0 else \
                  (lambda pd: _build_lease_compact(ctx, fs, card_w, tier, pd))
        imam, card = mk_imam(pad), mk_card(base_c)
        # Dono blocks hamesha ek hi height ke: lambe wale + (bachi hui jagah).
        # Imam ko jo extra jagah milti hai wo PEHLE qiston (installments) wali rows ko jati hai - title/naam/summary
        # bars ko nahi; phir bhi kami rahe to baqi rows ko barabar.
        h_i, h_c = _h(imam, imam_w), _h(card, card_w)
        target = max(h_i, h_c) + max(0.0, extra)
        n_i, n_c = _nrows(imam), _nrows(card)
        n_inst = len(getattr(imam, '_inst_rows', []))
        ie, x_i2 = 0.0, 0.0
        if target - h_i > 0.3 and n_inst:
            ie = min((target - h_i) / n_inst, MAX_INST_STRETCH)
            imam = mk_imam(pad, ie)
            h_i = _h(imam, imam_w)
        x_i = cap(target - h_i, n_i)
        if x_i > 0.3:
            x_i2 = x_i / n_i / 2.0
            imam = mk_imam(pad + x_i2, ie)
        x_c = cap(target - h_c, n_c)
        if x_c > 0.3:
            card = mk_card(base_c + x_c / n_c / 2.0)
        h_i, h_c = _h(imam, imam_w), _h(card, card_w)      # cap ki wajah se jo ab bhi chhota ho use poora bharo
        if h_i < h_c - 0.5:
            imam = mk_imam(pad + x_i2 + (h_c - h_i) / n_i / 2.0, ie)
        elif h_c < h_i - 0.5:
            card = mk_card(base_c + x_c / n_c / 2.0 + (h_i - h_c) / n_c / 2.0)
        row = Table([[imam, "", card]], colWidths=[imam_w, gap, card_w])
        row.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                 ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                                 ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0)]))
        return [row]
    is_urdu, shape, fb = ctx['is_urdu'], ctx['shape'], ctx['fonts']['bold']
    msg = ("زمین کا ٹھیکہ: اس عرصے کے لیے کوئی فعال ٹھیکہ نہیں" if is_urdu
           else "Zameen Ka Theka: No active leases for this period")
    strip = Table([[Paragraph("<b>%s</b>" % esc(shape(msg, is_urdu)), _ps('ls_none', fb, fs, "#334155", 1))]],
                  colWidths=[CONTENT_W])
    strip.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), _c("#f8fafc")),
                               ('BOX', (0, 0), (-1, -1), 0.8, _c("#047857")),
                               ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad)]))
    imam = _build_imam(ctx, fs, pad, CONTENT_W, tier)
    if extra > 0:
        n = _nrows(imam)
        imam = _build_imam(ctx, fs, pad + cap(extra, n) / n / 2.0, CONTENT_W, tier)
    return [imam, Spacer(1, 3), strip]


def _build_month_summary(ctx, fs, pad):
    """Saalana report ke shuru mein: mahine-ba-mahine khulasa (aamdani, ikhrajat, mahine ke aakhir ka bacha hua balance)."""
    is_urdu, shape, fb = ctx['is_urdu'], ctx['shape'], ctx['fonts']['bold']
    L = lambda ur, en: ur if is_urdu else en
    S = lambda t, st: Paragraph(esc(shape(t, is_urdu)), st)
    lead = round(fs * 1.25, 2)
    amt_w = 95
    widths = [CONTENT_W - 3 * amt_w, amt_w, amt_w, amt_w]
    title = _ps('ms_t', fb, fs + 1.5, GOLD_LIGHT, 1, round((fs + 1.5) * 1.25, 2))
    hdr = _ps('ms_h', fb, fs + 0.5, "#ffffff", 0, round((fs + 0.5) * 1.25, 2))
    hdr_r = _ps('ms_hr', fb, fs + 0.5, "#ffffff", 2, round((fs + 0.5) * 1.25, 2))
    txt = _ps('ms_x', fb, fs, INK, 0, lead)
    a_i = _ps('ms_i', fb, fs, "#15803d", 2, lead)
    a_e = _ps('ms_e', fb, fs, "#b91c1c", 2, lead)
    a_b = _ps('ms_b', fb, fs, "#0c4a6e", 2, lead)
    a_bn = _ps('ms_bn', fb, fs, "#b91c1c", 2, lead)
    tot = lambda col, al: _ps('ms_tt', fb, fs + 0.5, col, al, round((fs + 0.5) * 1.25, 2))
    rows = [[Paragraph("<b>%s</b>" % esc(shape(L("ماہ وار خلاصہ", "MONTH-WISE SUMMARY"), is_urdu)), title), "", "", ""],
            [S(L("مہینہ", "Month"), hdr), S(L("آمدنی", "Income"), hdr_r), S(L("اخراجات", "Expense"), hdr_r),
             S(L("مہینے کے آخر کا بقایا", "Closing Balance"), hdr_r)]]
    style = [
        ('FONTSIZE', (0, 0), (-1, -1), 1), ('LEADING', (0, 0), (-1, -1), 1),
        ('SPAN', (0, 0), (-1, 0)), ('BACKGROUND', (0, 0), (-1, 0), _c(EMERALD)),
        ('BACKGROUND', (0, 1), (-1, 1), _c(EMERALD_MID)), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 1), (-1, -1), 0.4, _c("#94a3b8")), ('BOX', (0, 0), (-1, -1), 1.2, _c(EMERALD)),
        ('TOPPADDING', (0, 0), (-1, -1), pad), ('BOTTOMPADDING', (0, 0), (-1, -1), pad),
        ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('NOSPLIT', (0, 0), (-1, -1)),
    ]
    bal = 0
    for k, (y, m, inc_l, exp_l) in enumerate(split_by_month(ctx['income_items'], ctx['expense_items'])):
        mi, me = sum(i['amount'] for i in inc_l), sum(e['amount'] for e in exp_l)
        bal += mi - me
        rows.append([S(month_label(ctx, y, m), txt), Paragraph(money(mi), a_i), Paragraph(money(me), a_e),
                     Paragraph(money(bal), a_bn if bal < 0 else a_b)])
        style.append(('BACKGROUND', (0, len(rows) - 1), (-1, len(rows) - 1), _c("#f0fdf4") if k % 2 == 0 else _c("#ffffff")))
    if len(rows) == 2:
        rows.append([S(L("اس عرصے میں کوئی آمدنی یا اخراجات درج نہیں۔", "No income or expenses recorded for this period."), txt), "", "", ""])
        style.append(('SPAN', (0, 2), (-1, 2)))
    else:
        rows.append([S(L("کل سال", "FULL YEAR"), tot("#ffffff", 0)),
                     Paragraph(money(ctx['total_income']), tot(GOLD_LIGHT, 2)),
                     Paragraph(money(ctx['total_expense']), tot("#fee2e2", 2)),
                     Paragraph(money(ctx['net_balance']), tot("#e0f2fe", 2))])
        style += [('BACKGROUND', (0, -1), (-1, -1), _c(EMERALD)), ('LINEABOVE', (0, -1), (-1, -1), 1.2, _c(GOLD))]
    tbl = Table(rows, colWidths=widths)
    tbl.setStyle(TableStyle(style))
    return tbl


def _build_bottom_annual(ctx, fs, pad):
    """Saalana report: imam ke 12 mahine ke records + lease. Side-by-side nahi (page se bara ho jata) - imam table
    poori chorai mein (page badal sakti hai, har mahine ka record ek tukde mein), phir lease card."""
    out = [_build_imam(ctx, fs, pad, CONTENT_W, 0, split=True), Spacer(1, 6)]
    if ctx['leases']:
        out.append(KeepTogether([_build_lease_compact(ctx, fs, CONTENT_W, 1, 0.8)]))
    else:
        out.append(_build_bottom(ctx, fs, pad, 0)[2])        # "koi lease nahi" ki patti
    return out


def _height(flowables):
    total = 0
    for fl in flowables:
        _, h = fl.wrap(CONTENT_W, 10 ** 7)
        total += h + getattr(fl, 'spaceBefore', 0) + getattr(fl, 'spaceAfter', 0)
    return total


# ==========================================================================
#  Public entry
# ==========================================================================
def _render_multipage(ctx, background_cb, levels):
    """Saalana report: ek font par ledger poore A4 pages mein phailta hai.

    * Header sirf pehle page par; ledger ke 2 header rows (title + column names) har page par dohraye jate hain
      (Table repeatRows=2).
    * Imam + lease ka block ek hi tukde mein rehta hai (KeepTogether) - woh page ke darmiyan se nahi katta;
      jagah na ho to poora agle page par.
    * Background (frame, footer) har page par background_cb se lagta hai.
    """
    import io
    target = ANNUAL_FS_URDU if ctx['is_urdu'] else ANNUAL_FS_EN
    idx = min(range(len(levels)), key=lambda i: abs(levels[i][0] - target))
    fs, pad, compact = levels[idx]
    bfs = max(BOTTOM_MIN, min(BOTTOM_MAX, round(fs * 0.9, 2)))
    story = list(_build_header(ctx, False))
    story += [_build_month_summary(ctx, fs, max(0.8, min(pad, 1.6))), Spacer(1, 6),
              _build_ledger(ctx, fs, pad), Spacer(1, 6)]
    story += _build_bottom_annual(ctx, bfs, max(0.5, min(pad, 1.6)))
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, pageCompression=1,
                          leftMargin=(PAGE_W - CONTENT_W) / 2, rightMargin=(PAGE_W - CONTENT_W) / 2,
                          topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
                          title="Masjid Financial Statement", author="Jameya Masjid")
    frame = Frame((PAGE_W - CONTENT_W) / 2, MARGIN_BOTTOM, CONTENT_W, FRAME_H, id='main',
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id='a4', frames=[frame], onPage=background_cb, pagesize=A4)])
    doc.build(story)
    return buf.getvalue(), {'font_size': fs, 'padding': pad, 'compact_header': False, 'bottom_font': bfs,
                            'bottom_tier': 0, 'fully_fit': True, 'pages': doc.page, 'multipage': True}


def render_monthly_pdf(ctx, background_cb):
    """Returns (pdf_bytes, info). info = {'font_size', 'single_page', 'pages'} (debug / tests).

    Fit ka tareeqa (page kabhi shrink nahi hota, sides khali nahi hote):
      1. Ledger ka sab se bara font dhoondte hain jis par imam + lease ka sab se tight roop (tier 2, BOTTOM_MIN font)
         bhi page mein aa jaye.
      2. Us ledger font par neeche ke sections ka sab se acha roop chunte hain: pehle bara font, phir
         roomy tier (0) se tight tier (2) ki taraf. Yani entries barhne par pehle imam/lease CHHOTE hote hain
         (font + compact format), aur ledger tabhi chhota hota hai jab neeche ke sections aur chhote na ho sakein.
      3. KeepInFrame(shrink) sirf aakhri emergency net hai (itni entries ke minimum par bhi na aaye).
    """
    import io
    levels = LEVELS_URDU if ctx['is_urdu'] else LEVELS_EN
    if ctx.get('is_annual'):                          # saalana: mahine-ba-mahine, multi-page (single page ki shart nahi)
        return _render_multipage(ctx, background_cb, levels)
    limit = FRAME_H - FIT_SAFETY
    LAST_TIER = BOTTOM_TIERS - 1
    cache = {}

    def top_part(i):
        if i not in cache:
            fs, pad, compact = levels[i]
            hdr = _build_header(ctx, compact)
            led = [_build_ledger(ctx, fs, pad), Spacer(1, 4)]
            cache[i] = (hdr, led, _height(hdr) + _height(led))
        return cache[i]

    def bottom_pad(i, tier):
        return max(0.4, min(levels[i][1], 1.6)) if tier == 0 else 0.5

    def bottom(i, bfs, tier):
        return _build_bottom(ctx, bfs, bottom_pad(i, tier), tier)

    def fits_cfg(i, tier, size):
        return top_part(i)[2] + _height(bottom(i, size, tier)) <= limit

    def find_level(tier, size):
        """Sab se bara ledger font (sab se chhota index) jis par bottom (tier, size) mein aa jaye."""
        lo, hi, got = 0, len(levels) - 1, None
        while lo <= hi:                               # binary search (bara -> chhota ledger font)
            mid = (lo + hi) // 2
            if fits_cfg(mid, tier, size):
                got, hi = mid, mid - 1
            else:
                lo = mid + 1
        if got is not None:                           # wrap ki wajah se height non-monotonic ho sakti hai: thora upar tak dobara dekho
            for j in range(got - 1, max(got - 13, -1), -1):
                if fits_cfg(j, tier, size):
                    got = j
        return got

    # Pehle koshish: ledger ka level aisa ke imam/lease kam az kam compact (tier 1) roop mein, BOTTOM_PREF_MIN font par
    # aa saken (qistein alag alag rows mein) - bashart ke ledger ka font LEDGER_PREF_MIN se chhota na ho.
    # Warna: sab se tight roop (tier 2) minimum font par.
    found = find_level(min(1, LAST_TIER), BOTTOM_PREF_MIN)
    if found is None or levels[found][0] < LEDGER_PREF_MIN:
        found = find_level(LAST_TIER, BOTTOM_MIN)
    fits = found is not None

    idx = found if fits else len(levels) - 1
    bfs, tier = BOTTOM_MIN, LAST_TIER
    if fits:
        top_h = top_part(idx)[2]
        top_fs = min(levels[idx][0], BOTTOM_MAX)
        sizes, v = [], top_fs
        while v >= BOTTOM_MIN - 1e-9:
            sizes.append(round(v, 2)); v -= 0.2
        for floor_sz in (BOTTOM_PREF_MIN, BOTTOM_MIN):       # floors ki exact value hamesha list mein hon
            if floor_sz <= top_fs + 1e-9 and floor_sz not in sizes:
                sizes.append(floor_sz)
        sizes.sort(reverse=True)
        # Pehle roomy FORMAT (tier 0 -> 2): jis mein qistein alag alag rows mein parhi ja saken. Font ko
        # BOTTOM_PREF_MIN tak ghatane ki ijazat hai. Koi tier us floor par bhi na aaye to purani tarteeb:
        # bara font pehle, phir roomy tier.
        pick = None
        for t in range(BOTTOM_TIERS):
            for size in sizes:
                if size < BOTTOM_PREF_MIN - 1e-9:
                    break
                if top_h + _height(bottom(idx, size, t)) <= limit:
                    pick = (size, t)
                    break
            if pick:
                break
        if pick is None:
            for size in sizes:
                hit = next((t for t in range(BOTTOM_TIERS) if top_h + _height(bottom(idx, size, t)) <= limit), None)
                if hit is not None:
                    pick = (size, hit)
                    break
        if pick:
            bfs, tier = pick
    header, led, top_h = top_part(idx)
    extra = 0.0
    if fits:                                          # bachi hui jagah imam/lease blocks bhar dein (neeche khali na rahe)
        extra = max(0.0, limit - top_h - _height(bottom(idx, bfs, tier)) - 1.0)
    story = list(header) + list(led) + _build_bottom(ctx, bfs, bottom_pad(idx, tier), tier, extra)
    chosen = levels[idx]
    if not fits:
        # aakhri emergency: itna data ke minimum par bhi single page mein nahi aaya
        story = [KeepInFrame(CONTENT_W, FRAME_H - FIT_SAFETY, story, mode='shrink')]

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, pageCompression=1,
                          leftMargin=(PAGE_W - CONTENT_W) / 2, rightMargin=(PAGE_W - CONTENT_W) / 2,
                          topMargin=MARGIN_TOP, bottomMargin=MARGIN_BOTTOM,
                          title="Masjid Financial Statement", author="Jameya Masjid")
    frame = Frame((PAGE_W - CONTENT_W) / 2, MARGIN_BOTTOM, CONTENT_W, FRAME_H, id='main',
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id='a4', frames=[frame], onPage=background_cb, pagesize=A4)])
    doc.build(story)
    return buf.getvalue(), {'font_size': chosen[0], 'padding': chosen[1], 'compact_header': chosen[2],
                            'bottom_font': bfs, 'bottom_tier': tier, 'bottom_extra': round(extra, 1), 'fully_fit': fits, 'pages': doc.page}