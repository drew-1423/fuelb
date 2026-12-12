# FuelB dashboard

The driver opens FuelB to see the latest eligible pump price, the direction of the next estimate and what the difference means for a fill-up. The analyst follows the source dates and controls behind that estimate, then checks separately recorded evidence.

| Role | Design |
| --- | --- |
| Canvas | Cool gray `#F4F6F6` in daylight, white `#FFFFFF` for data surfaces |
| Current quote | Deep petrol `#173637`, with source status and observation date attached |
| Text | Ink `#202A2F`, secondary `#4F5C61` |
| Selection and focus | Petrol green `#21665C`; selection also has a selected control state |
| Forecast series | Violet `#504A83` with outlined marks; historical replay uses amber `#8C5319` |
| Type and spacing | Readex Pro with local Latin and Arabic subsets, tabular digits for numbers, headings 27–33 px, compact 6/10/14/18/24/32 px spacing, 12 px radii |
| Status | Plain text identifies freshness, validation, holds and missing inputs. Semantic color reinforces the label. |

Give the current recorded price greater visual weight than the projection. Keep the provenance hierarchy visible on narrow viewports. Chart legends, line patterns, point marks and accessible text distinguish series. Dates use Beirut time where a verified clock is available. A calendar endpoint, projected date, and verified announcement are different pieces of evidence.

The market workspace moves from relative wholesale movements to dated quotes and the transmission to the pump. Align public series on shared observation dates for the relative comparison. Public provider reference widgets load on demand. The research workspace keeps retrospective scores, prospective outcomes and system quality distinct. Use the plain terminology established by the evidence and keep research and production statuses visible.

The layout uses native Streamlit controls with visible focus rings and responsive stacking. Chart gestures have toolbar controls and the historical price chart has a data view. Long tables can scroll within the table. The page must reflow at a 375 px viewport.

The FEULB wordmark uses white for FEU, pale green for L and a deeper green for B on the petrol background. Keep the original light sidebar and separate price cards. The fill-up result sits beneath a divider in a softly tinted panel. Source evidence and the Mediterranean source links share a row, with the public assessments available on demand. The review grid presents five cards in each of two rows when space permits and reflows on narrow screens.

Readex Pro v27 is distributed under the SIL Open Font License. See [the font license](static/readex-pro-OFL.txt).
