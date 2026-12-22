# Your own report kits

A kit is a folder `<name>/` with a `kit.ini`, the files of the document and a `style/` folder with everything that gives the
look (class, theme, templates, logo). `enb report new <kit> <name>` copies it to `report/<name>/` and fills `@@title@@`,
`@@subtitle@@`, `@@authors@@` and `@@date@@`.

This folder has three kits to adapt:

- `my-report`: LaTeX report, logo in the header and a colour for the headings (`style/style.tex`, `style/enbreport.cls`).
- `my-slides`: Beamer slides, logo on every slide and a colour (`style/style.tex`).
- `my-report-md`: Markdown report to PDF and HTML, logo and colour (`style/report.latex`, `style/report.css`).

To make them available in every project:

    enb install custom-kits ~/my_kits
    enb report kits add ~/my_kits
    enb report new my-report results --title "Results"

Replace `style/logo.png` with your logo and change the colour (`brand`) to adapt them. To make a kit of your own from a
document that you already have, copy its files into a new `<name>/`, put the look in `style/`, write the `kit.ini` (look at
these) and put `@@title@@`... where the title and authors go. See the documentation, "Your own kits".
