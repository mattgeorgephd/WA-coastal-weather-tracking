# Checking a day against the screenshots

The pipeline fills the weather columns from the daily capture PDFs. This page
explains how to check what it wrote, and what each flag means. Nothing here
replaces your judgement: FISHABLE (column C) and the landings are yours to
fill in, in the official table.

## What you have

* **The PDFs** in the Dropbox folder, one per page and capture time. They are
  the record. Since December 2026 the names look like
  `2026-12-01_090014_NOAA_Forecast.pdf`: date, time (24 hour, Pacific), page.
* **The AUTO workbook**, `Fishable_Days_La_Push.<years>.AUTO.xlsx`, in the
  same folder. The copy in Dropbox is refreshed at about 9:30 am and again
  at about 11:30 am, after the second bar report.
  * Sheet `LaPush` has the weather columns in the same rows and columns as
    the official table.
  * Sheet `Review` has one row per date with everything needed to check it.

The AUTO workbook is replaced at every run. Do not type into it; record your
checks in the official table.

## Checking one day

1. Open the AUTO workbook, sheet `Review`, and find the date (column A).
   "Table row" is the row of that date on the `LaPush` sheet and in the
   official table.
2. Read **Flags: what to look at**. An empty cell means all the expected
   pages were captured at the usual time and read without trouble. If there
   is a flag, see the list below.
3. Look along the row:
   * **Auto D ... Auto T** are the values the pipeline wrote, with the
     column letter of the table.
   * **Auto N note** is the restriction text that goes into the cell note of
     column N.
   * For each page there are three columns: the **file** the values came
     from, when it was **captured**, and the **page time**, which is the
     page's own time: when the forecast was issued, when the Coast Guard
     made the bar observation, when the buoy, the station or the river gauge
     last reported.
4. To confirm a value, open the PDF named in the row and compare:

   | Column | Where to look in the PDF |
   |---|---|
   | D, E | Forecast, first period ("Today"): the first wind range, for example "SW wind 10 to 15 kt" gives 15 and SW |
   | F | Same period: the first "Seas" range, upper number |
   | G | Same period: "Wave detail", the largest height |
   | I, J | Bar report at 9 am, the wind sentence: upper number and direction |
   | K | Bar report at 9 am: main channel and buoy line height, or the "on the series" height when one is given |
   | N | Bar report at 9 am: the Status column. The restriction text is beside it |
   | O, P | Buoy page, top block: Wind Speed and Wind Direction |
   | Q | Buoy page, wave summary: Swell Height (SwH) |
   | R | DI station page, top block: Wind Speed |
   | T | River page: the latest observed level against flood stage (37 ft), and any Flood Warning at the top |

   The 11 am bar report is a backup. It is used, and the row says so, only
   when the 9 am report was not from that day. The "Bar report file" column
   always names the report the values came from.

5. Copy the values you accept into the official table. If you copy cells
   across, copy only the weather columns (D to G, I to K, N to T). Leave C, H,
   L, M, U and V of the official table as they are.
6. Record your check in the official table, the way you do now.

## The three AID columns

On the right of the automatic values are three columns that start with "AID
ONLY, not a determination". Each applies the weather clause of the criteria
(seas 12 ft or less, wind 25 kt or less, river below flood stage) to the
numbers of one source:

* forecast: seas F and wind D, with river T;
* bar report: seas K and wind I, with river T;
* buoy: seas Q and wind O, with river T.

They say "met" or "not met", or stay empty when a number is missing. They do
not look at landings, they do not combine sources, and they do not decide
anything. They are there to save you the arithmetic.

## What each flag means

A flag starts with its kind. Several flags on one day are listed one per line.

**missing capture**
An expected page has no PDF for that day (forecast, bar report, buoy, DI
station or river). The cells that page feeds are empty. Look in the Dropbox
folder: if the PDF is there after all, tell whoever looks after the pipeline;
if it is not, fill the cells by hand from the live page or leave them empty,
as you would have. "1 of 2 bar report captures found" appears only when the
9 am bar report was not from that day and the 11 am backup is not there (yet).

**parse problem**
Something on a page could not be read, or had to be worked out. The flag
names the page, the capture time and what happened, for example "height read
from a number written without units", "wind direction read from a
misspelling" or "series height read from unusual wording" (the Coast Guard
wrote something like "10 TO 14 FEET STEEP ON THE SERIES"). The value may still be right. Open the PDF and check the cells
that page feeds. "The page had no observation on it" means the Coast Guard
block of the bar report page was empty when it was captured.

"Wind read from a later sentence" means the report used the word WIND twice
and the first one gave no speed, so columns I and J come from the second.
Words for a sea raised by the wind ("WIND CHOP", "WIND WAVES", "WIND SWELL")
are known and raise no flag. Any other wording does: check I and J against
the PDF. "Wind read from a speed in knots without the word WIND" means the
report gave the wind without naming it ("... ON THE SERIES.5 TO 10 KNOTS
EAST"), so I and J come from the speed in knots and the direction next to
it: check them against the PDF. "Wind not parsed" means no wind speed could
be read anywhere in the report: I and J are empty, fill them from the PDF.

**page still loading**
The river page was captured before its numbers appeared. Column T is left
empty for that day. Look up the level on the live page or in a later capture.

**unexpected hour**
Either a capture from outside the usual window (8:30 to 10:30 am, to 12:30
for the bar report) was used because no capture from the usual time was
found, or the time in the file name and the time inside the PDF differ by
more than 20 minutes. The values are from a different moment than usual.
Check the capture time in the row and decide whether the values still stand
for that morning.

**old observation**
The page itself showed an old reading: a bar observation from another day, a
buoy or station reading more than 3 hours old, a river level more than 6
hours old, or a forecast issued more than 14 hours before the capture. For
the buoy, the station, the river and the forecast the value was read
correctly but may not describe that morning. For the bar report it is
stricter: when neither the 9 am nor the 11 am capture shows a report from
that day, columns I, J, K and N are left empty. The flag names the report
that was on the page, so you can open that PDF and decide what to enter.

**fallback**
The bar values (I, J, K, N) did not come from the 9 am bar report. Either the
9 am report was not posted on time (the page still showed an earlier day's
observation), so the 11 am report was used; or the bar report page had no
observation on it, so the all-bars page captured the same morning was used.
The file name in the row says which, with "(all-bars page)" for the second
case. Check the values against that PDF.

**bar closed**
The bar report shows a closure rather than a restriction. Column N is
written as CLOSED on red, which is not one of the two usual entries. Check
column N by hand.

## If the official workbook is updated in place

This is optional and not part of the daily flow. When the pipeline fills the
official workbook itself, its `Review` sheet has four more columns:

* **Hand values kept** lists the cells where the table holds a value that
  differs from the automatic one, for example "D: table has 40, automatic
  value is 30". Your value stays. The pipeline never replaces a value typed
  by a person.
* **Checked by**, **Checked on** and **Notes** are yours. Whatever you type
  there is kept at every later run.

To correct an automatic value, type the right value over it. To make the
pipeline fill a cell again, empty the cell. Do not delete the hidden sheet
`_auto`; the pipeline uses it to tell its own values from yours.
