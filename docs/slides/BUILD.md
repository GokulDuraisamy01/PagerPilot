# Rebuild the existing slides

The canonical editable source is `PagerPilot_Slides.md`. The PDF is the primary presentation artifact; the PowerPoint export contains the rendered slides, following the existing deck format.

Exports were regenerated using Marp CLI 4.5.1 with local headless Chrome:

```text
npx --yes @marp-team/marp-cli@4.5.1 docs/slides/PagerPilot_Slides.md --html --pdf -o docs/slides/PagerPilot_Slides.pdf
npx --yes @marp-team/marp-cli@4.5.1 docs/slides/PagerPilot_Slides.md --html --pptx -o docs/slides/PagerPilot_Slides.pptx
```

Run from the project root. If Chrome is not detected automatically, pass `--browser-path` with its local executable path. The Markdown is trusted project source and uses HTML layout elements. After export, render/inspect all pages, check the 18-slide count, and confirm that the PDF and PowerPoint match the source revision.

Historical model results remain labeled as historical. The readiness fixes are described on the limitations slide and in `docs/READINESS_CHANGES.md`; local scripted validation is not presented as new real-model performance.
