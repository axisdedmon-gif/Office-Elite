# Make a budget

[Back to the main page](../README.md)

![A monthly budget with a chart](pictures/spreadsheet.png)

## The quick way
Choose **Monthly budget** on the start screen and type your own numbers over the examples. The differences, the total and the chart follow along.

## From an empty sheet
1. Choose **Blank sheet**.
2. Type `Item` in A1, `Planned` in B1 and `Actual` in C1. Press **Tab** to move right and **Enter** to move down.
3. Fill in a few rows under them.
4. In D2, type `=B2-C2` and press **Enter**.
5. Copy it down: select D2 to the last row and choose **Edit > Fill Down** (Ctrl+D). You can also drag the small square at the corner of the cell.
6. Below the numbers in column B, choose **Insert > Sum**.

## Make it readable
- **Format > Number Format…** turns numbers into money, percent or dates.
- **Format > Borders** and the paint bucket set the look.
- **View > Freeze at This Cell** keeps the headings in sight while you scroll.

## Add a chart
1. Select the cells to chart, headings included.
2. Choose **Insert > Chart…**, pick the kind and give it a title.
3. Drag the chart to move it, drag its corner to resize it, double-click it to change it.

## Sort and filter
Click a cell in the column and choose **Data > Sort Ascending**. **Data > Filter On or Off** puts a small button on each heading to hide rows.

## Handy formulas
| Type | to get |
|---|---|
| `=SUM(B2:B10)` | the total |
| `=AVERAGE(B2:B10)` | the average |
| `=IF(C2>B2,"Over","OK")` | a word that depends on the numbers |
| `=SUMIF(A2:A50,"Food",B2:B50)` | the total of matching rows |
| `=XLOOKUP("Rent",A2:A50,B2:B50)` | the number beside a name |
| `=TODAY()` | today's date |

**File > Save** makes an Excel file (`.xlsx`). **File > Export…** also offers PDF and CSV.
