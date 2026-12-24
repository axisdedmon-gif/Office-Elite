<div align="center">

<img src="docs/pictures/logo.png" width="96" alt="">

# Office Elite™ by Dedmon Technologies

**Documents, spreadsheets, presentations, images and PDF in one program.**
No account, no subscription, no internet needed.

[**Windows**](../../releases/latest/download/Office-Elite-Windows.zip) &nbsp;·&nbsp;
[**Linux**](../../releases/latest/download/Office-Elite-Linux.zip) &nbsp;·&nbsp;
[**Android**](../../releases/latest/download/Office-Elite-Android.apk)

</div>

![The start screen with templates](docs/pictures/start.png)

## Install

| | Download | Then | Needs |
|---|---|---|---|
| **Windows** | [Office-Elite-Windows.zip](../../releases/latest/download/Office-Elite-Windows.zip) | Right-click the zip, choose **Extract All**, open the new folder and double-click **Office Elite**. | Windows 10 or 11, 64-bit |
| **Linux** | [Office-Elite-Linux.zip](../../releases/latest/download/Office-Elite-Linux.zip) | Unzip it and run **office-elite**. To put it in your application menu, run `./add-to-menu.sh` once. | 64-bit Intel or AMD PC with a desktop |
| **Android** | [Office-Elite-Android.apk](../../releases/latest/download/Office-Elite-Android.apk) | Open the file on the phone and allow installing when Android asks. Turn on **Allow access to manage all files** at the first start. | Android 8 or newer, 64-bit ARM, 330 MB free |

**Windows says "Windows protected your PC"?** The program has no paid publisher certificate yet. Choose **More info**, then **Run anyway**.

**Linux opens a text editor instead?** Right-click `office-elite`, choose **Properties** and allow running it as a program.

**Scanning on Linux** needs the system's scanner package, `sane-utils` or `sane-backends`.

## What is in it

### Documents
![An MLA paper with live APA and Chicago versions beside it](docs/pictures/document.png)

Papers, letters, résumés and anything else on a page. **MLA, APA and Chicago** papers format themselves, and while you write in one style
the other two appear live beside your page. One click on **Use this** switches. Citations and the source list are written in the right style for you.
Also: tables with ready-made looks, pictures, links, lists, page numbers, find and replace.
**[Tutorial: write a paper](docs/documents.md)**

### Spreadsheets
![A monthly budget with a chart](docs/pictures/spreadsheet.png)

Formulas with about 100 functions, from `SUM` to `XLOOKUP`, plus charts, sorting, filters, number formats, frozen rows and several sheets in a file.
Templates for a budget, invoice, weekly schedule, grade book and task list already do the math.
**[Tutorial: make a budget](docs/spreadsheets.md)**

### Presentations
![A slide deck in the Story theme](docs/pictures/presentation.png)

Themes, layouts, shapes, pictures and speaker notes, with a full-screen slideshow.
**[Tutorial: build a slideshow](docs/presentations.md)**

### Images
![A banner with three layers](docs/pictures/image.png)

A picture editor with layers, masks, selections, brushes, clone stamp, gradients, text, color adjustments and filters. It opens and saves Photoshop files.
**[Tutorial: edit a picture](docs/images.md)**

### PDF and scans
![A PDF open for editing](docs/pictures/pdf.png)

Read, search and fill in PDFs, change the words on a page, highlight, draw, sign, black out, add a password, and turn, move, split or combine pages.
Scan paper, or photograph it, and the page is straightened, cleaned and made searchable.
**[Tutorial: edit, sign and scan](docs/pdf.md)**

### On your phone
![Four screens of the phone version](docs/pictures/phone.png)

The Android app is the same program with the same menus, worked with your fingers. *Scan* uses the camera.
**[Tutorial: working with your fingers](docs/phone.md)**

## Files it opens and saves

| | Opens | Saves or exports |
|---|---|---|
| Documents | Word `.docx`, `.txt`, `.md` | Word `.docx`, PDF, `.txt` |
| Spreadsheets | Excel `.xlsx`, `.csv`, `.tsv` | Excel `.xlsx`, PDF, `.csv`, `.tsv` |
| Presentations | PowerPoint `.pptx` | PowerPoint `.pptx`, PDF, `.png` |
| Images | `.psd`, `.png`, `.jpg`, `.webp`, `.bmp`, `.gif`, `.tif` | `.psd`, `.png`, `.jpg`, PDF |
| PDF | `.pdf` | `.pdf`, Word `.docx`, `.txt`, `.png` |

Older `.doc`, `.xls` and `.ppt` files are not supported.

## Your work stays yours

Files are saved on your own device. The Android app has no internet permission at all. Unsaved work is kept as a recovery copy and offered again
the next time you open the program.

## For developers

[How the project is put together and built](docs/building.md)

Office Elite is under the [MIT License](app/LICENSE). The downloads also contain free software under other licenses, listed with their texts and
sources inside each download (`Licenses/PARTS.txt`; in the Android app, `licenses/PARTS.txt`). Poppler, which reads PDF pages, is under the GNU General Public License.
