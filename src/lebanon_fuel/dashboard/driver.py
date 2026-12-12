"""Consumer and immutable-record views over the existing read-only contracts."""
from datetime import datetime, timezone
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
import math
import sqlite3

import pandas as pd
import streamlit as st

from lebanon_fuel.automation.health import build as health_contract
from lebanon_fuel.validation.live_score import previous_update
from . import data, experience as ux, served


def money(price):
    values=data.currency_values(price)
    st.markdown(f'<p class="currency-secondary">~${values["usd_20l"]:,.2f} USD / 20 L</p>',unsafe_allow_html=True)
    st.caption(f'{values["lbp_liter"]:,.0f} LBP / L · ~${values["usd_liter"]:,.2f} USD / L')


def build(root, snap, row):
    return health_contract(root, snap, row, reports_root=st.session_state.get("_report_snapshot_root"))


def read_report(root,path):
    try:return data.read_json(served.report_path(root, path))
    except (OSError,ValueError):return {}


def health_strip(health,row):
    checks=health['checks']
    release = checks['release_verification']['status']
    parts=[]
    for key,title in [('required_feeds','Market inputs'),('calibration','Prediction range'),('operational_integrity','System integrity')]:
        state=checks[key];status=state['status']
        label = {'ok':'Checked','warning':'Limited','failed':'Needs attention','unknown':'Not checked'}[status]
        if key=='required_feeds':
            label = {'ok':'Within freshness limit','warning':'Delayed','failed':'Missing or stale','unknown':'Not checked'}[status]
            labels={'nyh_gasoline':'EIA gasoline proxy','brent_spot':'EIA Brent'}
            detail=' · '.join(f'{labels.get(sid,sid.replace("_"," "))}: {v.get("observation_date") or "missing"}' for sid,v in state.get('feeds',{}).items()) or 'Required feed dates need review'
        elif key=='calibration':
            levels = [f'{level}%' for level in (80,90) if row is not None and ux.released_bounds(row,level)]
            status = 'ok' if levels else 'warning' if row is not None else 'unknown'
            label = 'Available' if levels else 'Collecting outcomes' if row is not None else 'Awaiting forecast'
            detail = ' and '.join(levels) + ' prediction ranges' if levels else 'See validation details'
        elif key=='operational_integrity':
            severity = {'ok': 0, 'warning': 1, 'unknown': 2, 'failed': 3}
            status = max((status, release), key=severity.__getitem__)
            label = {'ok':'Passed','warning':'Limited','failed':'Needs attention','unknown':'Not checked'}[status]
            audit_detail = (f'{state["missing_files"]} original captures missing' if state.get('missing_files')
                            else 'Strict audit passed' if state['status'] == 'ok' else 'Strict audit needs review')
            release_detail = {'ok':'release verified','warning':'release binding limited',
                              'unknown':'release unverified','failed':'release verification failed'}[release]
            detail = f'{audit_detail} · {release_detail} · software and artifact integrity'
        parts.append(f'<div class="trust-item {status}"><strong>{title}</strong><span>{label}</span><small>{escape(detail)}</small></div>')
    st.markdown('<section class="trust-strip" aria-label="Forecast trust indicators">'+''.join(parts)+'</section>',unsafe_allow_html=True)
    if checks['operational_integrity']['status']=='failed':
        st.error('The latest evidence audit failed. Open Data Quality to see the checks that need attention.')
    if release == 'failed':
        st.error('Release verification failed. Open Data Quality for the verification result.')


def range_status(row):
    if row is None:
        st.info('A prediction range needs a current eligible forecast. No range is calculated for an unavailable estimate.')
        return
    progress=ux.readiness(row)
    available=[(level,ux.released_bounds(row,level)) for level in (80,90)] if row is not None else []
    available=[(level,bounds) for level,bounds in available if bounds]
    if available:
        for level,(low,high) in available:
            st.write(f'{level}% pointwise prediction range · **{low:,.0f}–{high:,.0f} LBP / 20 L**')
        if len(available)==1:st.caption('The other interval level remains withheld; no range is inferred by scaling this one.')
    else:
        st.caption(f'Range validation needs {progress["minimum_cases"]} matched outcomes and {progress["minimum_tests"]} chronological tests with acceptable coverage. So far, {progress["cases"]} outcomes and {progress["tests"]} tests qualify.')


def share(current,row,settings):
    if row is not None and not row.get('record_hash'):
        st.caption('This estimate has no immutable sharing identifier. Share a saved ledger forecast instead.')
        return
    text=ux.briefing(current,row,settings)
    payload=json.dumps(text).replace('<',r'\u003c')
    st.html('''<button id="fuel-copy-brief" type="button">Copy fuel outlook</button>
    <span id="fuel-copy-status" role="status"></span><script>
    (()=>{document.getElementById('fuel-copy-brief').onclick=async()=>{try{await navigator.clipboard.writeText('''+payload+''');document.getElementById('fuel-copy-status').textContent='Fuel outlook copied.';}catch(e){document.getElementById('fuel-copy-status').textContent='Clipboard blocked. Open the preview and select or copy the text, or download the briefing.';}};})();</script>''',unsafe_allow_javascript=True)
    with st.expander('Preview fuel outlook'):
        st.code(text,language=None)
        st.download_button('Download fuel outlook',text,'lebanon-gasoline-brief.txt','text/plain')
    if row is not None:
        st.link_button('Open exact saved forecast',ux.permalink(row['record_hash']))


def change_metric(forecast):
    change, base = forecast['predicted_change'], forecast['base_price']
    return dict(delta=f'{change:+,.0f} LBP ({change / base:+.2%})',
                delta_color='normal' if change else 'off')


def quote_units(price):
    units = data.currency_values(price)
    st.caption(f'{units["lbp_liter"]:,.0f} LBP / L · ≈${units["usd_liter"]:,.2f} USD / L')


def quote_lead(label, price, *, change=None, base=None):
    """Give the value, unit, and direction independent typographic roles."""
    if isinstance(price, str):
        content = f'<p class="fuel-quote-unavailable">{escape(price)}</p>'
    else:
        units = data.currency_values(price)
        amount = (f'<p class="fuel-quote-value"><strong>{price:,.0f}</strong> '
                  '<span>LBP / 20 L</span></p>')
        usd = f'<span class="fuel-quote-usd">≈${units["usd_20l"]:,.2f} USD</span>'
        movement = ''
        if change is not None:
            direction = 'down' if change < 0 else 'up' if change > 0 else 'flat'
            label_direction = {'down': 'Down', 'up': 'Up', 'flat': 'No change'}[direction]
            detail = f' {abs(change):,.0f} LBP' if change else ''
            if change and base:
                detail += f' ({change / base:+.2%})'
            movement = f'<span class="fuel-quote-movement {direction}">{label_direction}{detail}</span>'
        content = f'{amount}<p class="fuel-quote-support">{usd}{movement}</p>'
    st.html(f'<div class="fuel-quote-lead"><h2>{escape(label)}</h2>{content}</div>')


def price_panels(current, reason, prices, forecast, *, forecasting_enabled):
    with st.container(key='driver_prices'):
        recorded, estimate = st.columns(2)
        with recorded, st.container(key='recorded_quote'):
            if current:
                price = current['price_lbp_20l']
                previous = previous_update(prices, current)
                change = price - previous['price_lbp_20l'] if previous else None
                quote_lead('Current recorded price', price, change=change)
                status = data.STATUS.get(current['verification_status'], 'Evidence under review')
                if current['verification_status'] == data.PROVISIONAL_PRICE:
                    sources = {item['id'] for item in current.get('corroborating_sources', [])}
                    partner = 'TotalEnergies' if 'totalenergies' in sources else 'Taqtek' if 'taqtek' in sources else 'another source'
                    status = f'Provisional · IPT + {partner}'
                st.caption(f'{status} · Observed {current["source_date"]}')
                with st.expander('Recorded price details'):
                    quote_units(price)
                    age = current['age_days']
                    if age:
                        st.caption(f'{age} {"day" if age == 1 else "days"} since observation.')
                    if previous:
                        st.caption(f"{change:+,} LBP / 20 L since the preceding eligible price on {previous['source_date']}.")
                    archive = current.get('previous_verified_price')
                    archive_date = current.get('previous_verified_date')
                    if archive and archive_date and (current['verification_status'] == data.PROVISIONAL_PRICE
                                                     or not previous or previous['source_date'] != archive_date):
                        st.caption(f'Last government-backed record · {archive:,.0f} LBP / 20 L on {archive_date}.')
                        if not previous or previous['source_date'] != archive_date:
                            st.caption(f'{price - archive:+,} LBP / 20 L since that record. The span can cover multiple updates.')
            else:
                quote_lead('Current recorded price', 'Needs verification')
                st.caption(reason)
                latest = max(prices, key=lambda record: record['source_date']) if prices else {}
                quote = latest.get('price_lbp_20l')
                if quote and math.isfinite(float(quote)) and float(quote) > 0:
                    st.caption(f'Unconfirmed quote · {quote:,.0f} LBP / 20 L · {latest["source_date"]}')
                    if (latest.get('source_url') or '').startswith('https://'):
                        st.link_button('View latest quoted source', latest['source_url'])
        with estimate, st.container(key='forecast_quote'):
            if forecast is None:
                quote_lead('Predicted price', 'Awaiting eligible inputs' if forecasting_enabled else 'Forecasting disabled')
                if forecasting_enabled:
                    st.warning('No current absolute-price forecast is available. See Data Quality for the reason.')
                st.link_button('Open Data Quality', '?view=quality')
            else:
                spec = json.loads(forecast['target_json'])
                tier = spec.get('tier')
                view = data.forecast_view(pd.Series(forecast))
                price = forecast['predicted_price']
                base = forecast['base_price']
                change = forecast['predicted_change']
                quote_lead('Predicted price', price, change=change, base=base)
                with st.container(key='forecast_schedule'):
                    label = 'Validated estimate' if tier == 1 else 'Research estimate'
                    approval = ' · Production approval pending' if tier != 1 else ''
                    st.caption(f'{label}{approval} · {view["schedule"]}')
                with st.expander('Forecast price details'):
                    quote_units(price)
                    if not any(ux.released_bounds(forecast, level) for level in (80, 90)):
                        st.caption("Validated prediction range pending.")
                    st.caption("Issued · " + data.beirut_time(forecast.get("created_at") or forecast.get("origin")))
                    base_date = spec.get('base_source_date')
                    date_note = f' on {base_date}' if base_date and (current is None or current['source_date'] != base_date) else ''
                    sign = '−' if change < 0 else '+' if change > 0 else ''
                    st.caption(f'From {base:,.0f} LBP / 20 L{date_note} · approx. {sign}${abs(change) / data.DISPLAY_FX:,.2f} USD change')


def _submit_fill_up(*, add_can=False):
    liters = st.session_state.tank_liters
    if add_can:
        liters = min(200, liters + 20)
        st.session_state.tank_liters = liters
    else:
        st.session_state.calculated_tank_liters = liters
    st.session_state.fill_up_draft = liters


def fill_up(forecast, *, current_price=None):
    st.subheader('Your fill-up')
    if current_price is None and forecast is None:
        st.caption('An eligible pump price is needed to calculate a fill-up.')
        return
    mode = st.radio('Fill-up by', ['Liters', 'USD budget'], horizontal=True,
                    label_visibility='collapsed', key='fill_up_mode')
    if mode == 'USD budget':
        if current_price is None:
            st.caption('A current recorded pump price is needed to convert a USD budget to liters.')
            return
        with st.form('fill_up_budget', border=False):
            amount = st.number_input('Budget · USD', min_value=0.01, step=5.0, format='%.2f',
                                     value=st.session_state.get('calculated_tank_budget', 50.0),
                                     key='tank_budget_usd')
            if st.form_submit_button('Calculate', type='primary', width='stretch'):
                st.session_state.calculated_tank_budget = amount
        budget = st.session_state.get('calculated_tank_budget', 50.0)
        liters = budget / data.currency_values(current_price)['usd_liter']
    else:
        with st.form('fill_up_volume', border=False, enter_to_submit=False):
            st.number_input('Fill-up size · liters', min_value=1, max_value=200,
                            value=st.session_state.get('fill_up_draft', 20), key='tank_liters')
            add, calculate = st.columns(2)
            with add, st.container(key='fill_up_add'):
                st.form_submit_button('+20 L', width='stretch', on_click=_submit_fill_up,
                                      kwargs={'add_can': True})
            with calculate:
                st.form_submit_button('Calculate', width='stretch', type='primary', on_click=_submit_fill_up)
        liters = st.session_state.get('calculated_tank_liters', 20)

    with st.container(key='fill_up_result'):
        if mode == 'USD budget':
            st.markdown(f'<p class="fill-up-total">{liters:,.1f} L</p>', unsafe_allow_html=True)
            st.caption(f'${budget:,.2f} at the current recorded price')
        elif current_price is not None:
            cost = current_price * liters / 20
            st.markdown(f'<p class="fill-up-total">${cost / data.DISPLAY_FX:,.2f}</p>', unsafe_allow_html=True)
            st.caption(f'For {liters} L at the current recorded price · {cost:,.0f} LBP')

        if forecast is None:
            st.caption('Next-price comparison is awaiting an eligible forecast.')
        elif current_price is not None:
            next_cost = forecast['predicted_price'] * liters / 20
            delta = next_cost - current_price * liters / 20
            change = 'no estimated change' if abs(delta) < 1 else f'${abs(delta) / data.DISPLAY_FX:,.2f} {"less" if delta < 0 else "more"}'
            st.markdown(f'**~${next_cost / data.DISPLAY_FX:,.2f} next** ({change})')
            st.caption(f'{next_cost:,.0f} LBP for the same {liters:,.1f} L if the estimate is realized.')
        else:
            change = float(forecast['predicted_change']) * liters / 20
            direction = 'less' if change < 0 else 'more'
            st.markdown(f'**{abs(change):,.0f} LBP {direction}**' if change else '**No estimated change**')
            st.caption(f'For {liters} L if the estimate is realized.')


def mediterranean_assessments():
    st.subheader('Mediterranean gasoline')
    st.markdown(
        'Lebanon imports refined gasoline. Mediterranean cargo assessments help explain what buyers '
        'in the region may pay. FOB reflects the price at loading. CIF includes cost, insurance and freight '
        'to the destination port.'
    )
    st.caption(
        'CommodityScope publishes FOB and CIF reference pages. FuelB collects licensed assessments privately '
        'for research. The dashboard’s current estimate uses the active Hybrid model with public market proxies.'
    )
    _assessment_links()
    public_widgets = st.expander('Public CommodityScope assessments', on_change='rerun', key='public_med_widgets')
    if public_widgets.open:
        with public_widgets:
            _public_assessment_widgets()


ASSESSMENTS = (
    ('FOB', 'CS-MED-MOG10', 'https://commodityscope.com/markets/gasoline-10ppm-mediterranean-fob'),
    ('CIF', 'CS-MED-MOG10-CIF', 'https://commodityscope.com/markets/gasoline-10ppm-mediterranean-cif'),
)

# The public embed sends this readiness message from its own origin. An iframe
# load event alone also fires for error documents, so keep the source fallback
# visible until the provider frame reports a valid size for the requested code.
ASSESSMENT_READY = """window.addEventListener('message', (event) => {
  const frame = document.querySelector('iframe');
  const {source, code, height} = event.data || {};
  if ((event.origin === 'https://commodityscope.com' || event.origin === 'null') &&
      event.source === frame?.contentWindow &&
      source === 'commodityscope-embed' && code === document.body.dataset.series &&
      Number.isFinite(height) && height >= 80 && height <= 640) {
    const size = Math.ceil(height);
    frame.style.height = size + 'px';
    document.body.classList.add('loaded');
    window.parent.postMessage({source: 'fuelb-public-assessment', code, height: size}, '*');
  }
});"""
ASSESSMENT_SCRIPT_HASH = b64encode(sha256(ASSESSMENT_READY.encode()).digest()).decode('ascii')

# Only the app's opaque assessment frames can resize their own viewport.
ASSESSMENT_LAYOUT = """<script>
(() => {
  if (window.fuelbAssessmentLayoutBound) return;
  window.fuelbAssessmentLayoutBound = true;
  window.addEventListener('message', (event) => {
    const {source, code, height} = event.data || {};
    if (event.origin !== 'null' || source !== 'fuelb-public-assessment' ||
        !Number.isInteger(height) || height < 80 || height > 640) return;
    const frame = [...document.querySelectorAll('iframe.assessment-frame')].find(
      item => item.contentWindow === event.source && item.dataset.series === code
    );
    if (frame) frame.style.height = (height + 2) + 'px';
  });
})();
</script>"""


def _assessment_links():
    links = ''.join(
        f'<a href="{url}" target="_blank" rel="noopener noreferrer">{basis} source and date</a>'
        for basis, _, url in ASSESSMENTS
    )
    st.html(f'<div class="fuel-assessment-links">{links}</div>')


def _public_assessment_widgets():
    with st.container(key='assessment_widgets'):
        st.html(ASSESSMENT_LAYOUT, unsafe_allow_javascript=True)
        st.caption('CommodityScope · Gasoline 10 ppm · USD per metric tonne')
        for column, (basis, code, _) in zip(st.columns(2), ASSESSMENTS, strict=True):
            # Run the official embed loader in a frame with an opaque origin.
            widget = (
                '<!doctype html><html lang="en"><meta charset="utf-8">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                f"script-src https://commodityscope.com 'sha256-{ASSESSMENT_SCRIPT_HASH}'; frame-src https://commodityscope.com; "
                'style-src \'unsafe-inline\'; base-uri \'none\'">'
                '<style>body{margin:0;color:#182e2b;font:14px/1.45 Arial,sans-serif}'
                'main{display:grid;align-content:center;min-height:124px;padding:12px 16px;box-sizing:border-box}'
                'strong{font-size:17px}p{margin:6px 0 0}iframe{min-width:0!important;max-width:100%!important}'
                'body:not(.loaded) iframe{visibility:hidden;position:absolute;inset:0}body.loaded main{display:none}</style>'
                f'<body data-series="{code}"><main><strong>{basis} gasoline</strong>'
                '<p>See the provider’s source page for the latest published assessment.</p></main>'
                f'<script>{ASSESSMENT_READY}</script>'
                f'<script src="https://commodityscope.com/embed.js" data-series="{code}" data-theme="light" async></script>'
                '</body></html>'
            )
            # Keep the outer Markdown block on one line. The HTML parser
            # restores the original script newlines before CSP validation.
            srcdoc = escape(widget, quote=True).replace('\n', '&#10;')
            with column:
                st.markdown(
                    f'<iframe title="CommodityScope {basis} assessment" '
                    'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox" '
                    'referrerpolicy="no-referrer" loading="lazy" '
                    f'class="assessment-frame" data-series="{code}" '
                    f'srcdoc="{srcdoc}"></iframe>',
                    unsafe_allow_html=True,
                )


def _source_evidence(prices):
    cadence=data.decree_hazard_context(prices)
    if cadence['sample_size']:
        st.caption(f"{cadence['tue_fri_share']:.0%} of the latest {cadence['sample_size']} dated price observations fall on Tuesday or Friday. This is a historical source-date pattern, not an announcement probability or a verified publication time.")
    for record in reversed(prices[-8:]):
        st.write(f"{record['source_date']} · {record.get('price_lbp_20l') or 'Unresolved'} LBP / 20 L · {data.STATUS.get(record['verification_status'],'Under review')}")
        if (record.get('source_url') or '').startswith('https://'):st.link_button('View source · '+record['source_date'],record['source_url'])
    st.caption('Older quotes are evidence history, not competing current prices. Gaps between records may contain unobserved decisions.')


def _overview_tools(current, row, settings, prices, health):
    with st.container(key='driver_tiles', gap='small'):
        outlook, evidence = st.columns(2, gap='small')
        with outlook, st.popover('Fuel outlook', icon=':material/content_copy:', width='stretch'):
            share(current, row, settings)
        with evidence, st.popover('Source evidence', icon=':material/description:', width='stretch'):
            _source_evidence(prices)
        validation, alerts = st.columns(2, gap='small')
        with validation, st.popover('Validation details', icon=':material/verified:', width='stretch'):
            if row is not None:
                status = ux.freshness(row, settings)
                st.caption(f'Issued {data.beirut_time(status["issued"])} · Expires {data.beirut_time(status["expires"])}')
                if json.loads(row['target_json']).get('tier') != 1:
                    st.caption('Production approval pending.')
            range_status(row)
            st.json(health)
        with alerts:
            st.link_button('Alert center', '?view=alerts', icon=':material/notifications:', width='stretch')


def overview(root, snap, settings, row, refresh_controls, open_workspace, price_history):
    current, reason = ux.current_price(snap['prices'], maximum_age_days=settings['collection']['stale_after_days'])
    health = build(root, snap, row)
    with st.container(key='driver_header'):
        heading, capture = st.columns([1.5, 1], vertical_alignment='bottom')
        with heading, st.container(key='driver_heading'):
            st.title('Lebanon gasoline 95')
        with capture, st.container(key='driver_capture'):
            st.caption('Last capture · ' + data.beirut_time(snap.get('latest_capture')))

    price_panels(current, reason, snap['prices'], row,
                 forecasting_enabled=settings.get('forecasting', {}).get('enabled') is True)
    with st.container(key='driver_workspace'):
        utility, chart = st.columns([1, 2])
        with utility, st.container(key='driver_utility'):
            fill_up(row, current_price=current['price_lbp_20l'] if current else None)
            st.caption(f'Approximate USD conversion uses {data.DISPLAY_FX:,.0f} LBP per USD.')
        with chart, st.container(key='driver_chart'):
            with st.container(key='driver_chart_header'):
                st.subheader('Price history and outlook')
                with st.container(key='driver_actions'):
                    st.button('Price trajectory', on_click=open_workspace, args=('trajectory',),
                              key='overview_trajectory', width='stretch')
                    st.button('Predicted vs actual', on_click=open_workspace, args=('performance', 'actual'),
                              key='overview_comparison', width='stretch')
            price_history()
    with st.container(key='driver_lower'):
        tools, markets = st.columns([1, 1.8])
        with tools, st.container(key='driver_resources'):
            _overview_tools(current, row, settings, snap['prices'], health)
            health_strip(health, row)
        with markets, st.container(key='driver_mediterranean'):
            st.subheader('Mediterranean gasoline')
            _assessment_links()
            _public_assessment_widgets()
            st.link_button('Global energy markets', '?view=markets')
    refresh_controls(snap, row)


def forecast_page(root,ledger_path,record_hash,settings,show_chart):
    st.title('Saved forecast')
    st.caption('An immutable research record · not a replacement with today’s estimate')
    try:row=ux.saved_forecast(ledger_path,record_hash)
    except (ValueError,OSError,sqlite3.Error):
        st.error('The forecast link is invalid or its ledger is unavailable. Open the current dashboard or retry later.')
        return
    if row is None:
        st.warning('This forecast was not found in this deployment. It may not yet be synchronized; no newer prediction has been substituted.')
        return
    spec=json.loads(row['target_json']);status=ux.freshness(row,settings)
    st.metric('Original predicted price',f'{row["predicted_price"]:,.0f} LBP / 20 L')
    money(row['predicted_price'])
    st.write(f'Original starting price **{row["base_price"]:,.0f} LBP** · predicted change **{row["predicted_change"]:+,.0f} LBP**')
    st.caption('Issued '+data.beirut_time(row['created_at'])+' · '+row['horizon']+' · target '+data.forecast_view(pd.Series(row))['schedule'])
    st.warning(status['status']+' · expiry '+data.beirut_time(status['expires'])+'. A saved record remains accessible after it expires.')
    st.caption('Only Hybrid is the active forecasting family. Production approval remains withheld unless a dated review says otherwise.')
    for level in (80,90):
        saved=spec.get('interval_80') if level==80 else [row.get('interval_low'),row.get('interval_high')]
        if saved and all(v is not None and math.isfinite(float(v)) for v in saved):
            lo,hi=[row['base_price']+float(v) for v in saved]
            nominal=spec.get('interval_nominal' if level==90 else 'interval_80_nominal')
            label=f'Originally published {level}% interval' if nominal==level/100 else 'Original saved interval · nominal level not documented'
            st.write(f'{label}: {lo:,.0f}–{hi:,.0f} LBP / 20 L')
            st.caption('Released live calibration evidence' if ux.released_bounds(row,level) else 'Original saved candidate interval; current release evidence does not support presenting it as calibrated.')
        else:st.caption(f'No {level}% interval was published with this forecast.')
    if row.get('actual_price') is not None:
        st.subheader('Subsequent matched outcome')
        st.write(f"{row['actual_price']:,.0f} LBP / 20 L · error {row['predicted_price']-row['actual_price']:+,.0f} LBP")
        st.caption(str(row.get('evaluation_kind'))+' · '+str(row.get('recorded_target_date'))+' · provisional evidence is not an official effective-time confirmation.')
    else:st.info('No eligible matched outcome is saved yet. This is not a zero-error result.')
    inputs=row['snapshot'].get('inputs',{})
    with st.expander('Original source evidence and market dates',expanded=True):
        anchor=inputs.get('anchor') or {}
        st.write('Original anchor date · '+str(anchor.get('source_date','Not saved'))+' · '+data.STATUS.get(anchor.get('verification_status'),'Evidence not saved'))
        market=inputs.get('available_market_inputs') or {}
        st.dataframe([{'Input':sid,'Observed':r.get('observation_date'),'Value':r.get('value'),'Source':r.get('source_url')} for sid,r in market.items() if isinstance(r,dict)],hide_index=True)
        st.caption('These dates come from the original saved snapshot, not today’s market feeds.')
        if (anchor.get('source_url') or '').startswith('https://'):st.link_button('Original anchor source',anchor['source_url'])
    with st.expander('Immutable identity and original inputs'):
        st.code('Forecast hash: '+record_hash+'\nArtifact: '+str(spec.get('artifact_sha256'))+'\nModel version: '+row['model_version']+'\nSnapshot: '+row['snapshot_id'])
        st.json(row['snapshot'])
    share(anchor,row,settings)
    st.link_button('Return to Price Overview','?view=driver')


def alert_center(root,snap,row,ledger_path):
    st.title('Alert center')
    st.caption('In-app only · no messages are sent · acknowledgements last for this browser session')
    threshold=st.number_input('Alert when estimated change reaches · LBP / 20 L',min_value=1000,max_value=1000000,value=int(st.session_state.get('_alert_threshold',30000)),step=1000,key='alert_threshold',on_change=lambda:st.session_state.update(_alert_threshold=st.session_state.alert_threshold))
    if row is None:
        try:
            saved=data.live_ledger_rows(ledger_path)
            saved=saved.loc[saved.horizon.eq('decision_1') & saved.family.eq('G_hybrid')]
            row=saved.iloc[-1] if len(saved) else None
        except (OSError,sqlite3.Error):pass
    events=ux.alerts(snap['prices'],row,build(root,snap,row),read_report(root,'reports/operations/latest_run.json'),threshold)
    acknowledged=st.session_state.setdefault('_acknowledged_alerts',set())
    show_read=st.checkbox('Show acknowledged alerts',value=False)
    visible=[r for r in events if show_read or r['id'] not in acknowledged]
    st.caption(f'{len(visible)} visible / {len(events)} distinct current events. Repeated page loads do not create duplicate events.')
    if not visible:st.info('No unacknowledged alerts at this threshold. The data and governance views remain available.')
    for event in visible:
        with st.container(border=True):
            st.subheader(event['title'])
            st.write(event['message'])
            st.caption('Evidence timestamp · '+data.beirut_time(event['timestamp']) if event['timestamp'] else 'Event time unavailable; no timestamp invented')
            st.caption('Evidence · '+str(event['evidence']))
            if event['id'] not in acknowledged and st.button('Acknowledge',key='ack_'+event['id']):
                acknowledged.add(event['id']);st.rerun()
    st.caption('External delivery is disabled. This release has no email, SMS or WhatsApp delivery adapter; copying a briefing is a separate user action.')
