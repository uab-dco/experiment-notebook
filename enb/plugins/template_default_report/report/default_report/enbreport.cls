% Generic report class used by the default report of `enb report` (report/default_report/report.tex).
% It is yours once it is in your project: `enb report` copies it only if it is missing and never overwrites it.
\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{enbreport}[2026/12/09 Generic report class for the default report of enb]
\LoadClass[11pt,a4paper]{article}

\RequirePackage[utf8]{inputenc}
\RequirePackage[T1]{fontenc}
\RequirePackage[scaled=.92]{helvet}
\RequirePackage[a4paper,left=2cm,right=2cm,top=28mm,bottom=20mm,headheight=14pt]{geometry}
\RequirePackage{graphicx}
\RequirePackage{booktabs}
\RequirePackage{longtable}
\RequirePackage{array}
\RequirePackage[labelfont=bf]{caption}
\RequirePackage{placeins}
\RequirePackage{fancyhdr}
\RequirePackage{lastpage}
\RequirePackage[colorlinks=false,pdfborder={0 0 0}]{hyperref}

% Contents of the title block: renew them in the document
\newcommand{\documentTitle}{Report}
\newcommand{\documentSubtitle}{}
\newcommand{\documentDate}{\today}

\renewcommand{\familydefault}{\sfdefault}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0.6em}

\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{\small\textbf{\documentTitle}}
\fancyhead[R]{\small\documentDate}
\fancyfoot[R]{\small\thepage/\pageref{LastPage}}
\renewcommand{\headrulewidth}{0.4pt}
\fancypagestyle{plain}{\fancyhf{}\fancyfoot[R]{\small\thepage/\pageref{LastPage}}\renewcommand{\headrulewidth}{0pt}}

\renewcommand{\maketitle}{%
  \begin{center}
    {\Huge\bfseries\documentTitle\par}
    \vspace{0.4em}
    {\Large\documentSubtitle\par}
    \vspace{0.4em}
    {\large\documentDate\par}
  \end{center}
  \vspace{1em}
}

% \fitwidth{<table>}: the table as it is if it fits in the line, else scaled down to the width of the line
\newsavebox{\enbtablebox}
\newcommand{\fitwidth}[1]{%
  \sbox{\enbtablebox}{#1}%
  \ifdim\wd\enbtablebox>\linewidth
    \resizebox{\linewidth}{!}{\usebox{\enbtablebox}}%
  \else
    \usebox{\enbtablebox}%
  \fi
}
