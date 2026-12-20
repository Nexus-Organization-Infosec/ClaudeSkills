/* Interface texts. deck.json "lang" picks the set, deck.json "strings" overrides single entries or adds another language. */
window.DECK_STRINGS = {
  en: {
    slide: 'slide', slideOf: 'Slide {n} of {all}', allSlides: 'All slides', loading: 'Preparing the slides', shortcuts: 'Keyboard shortcuts',
    fullscreen: 'Fullscreen (F)', prev: 'Previous slide', next: 'Next slide', about: 'about', then: 'Next', end: 'End',
    help: [['→ ↓ Space', 'next slide'], ['← ↑', 'previous slide'], ['Home / End', 'first / last slide'], ['Number + Enter', 'jump to slide'], ['F', 'fullscreen'], ['R', 'play the effects of this slide again'], ['N', 'notes on/off'],
      ['P', 'presenter view (second window)'], ['K', 'print index cards'], ['B', 'black screen'], ['Ctrl + P', 'print / PDF, one slide per page']],
    presenterHint: 'Presenter view: extend the desktop (Win + P on Windows), press P, drag the slide window onto the projector and press F there.',
    popupBlocked: 'The window was blocked. Allow pop-ups for this file and press <kbd>P</kbd> again.', presenterOpen: 'Presenter view is open. Drag this window onto the projector and press <kbd>F</kbd> there.',
    jump: 'Jump to slide <kbd>{n}</kbd> … Enter', keysHint: '<kbd>F</kbd> fullscreen · <kbd>R</kbd> replay · <kbd>N</kbd> notes · <kbd>P</kbd> presenter view · <kbd>K</kbd> index cards · <kbd>?</kbd> help',
    presenter: 'Presenter view', current: 'Current slide', upNext: 'Up next', goal: 'Goal {goal}, at most {max} · this slide about', timerStart: 'Start timer', timerRuns: 'Running', timerReset: 'Reset',
    black: 'Black', showSlide: 'Show slide', connected: 'connected to the slide window', notConnected: 'no slide window connected: open the presentation and press P there',
  },
  de: {
    slide: 'Folie', slideOf: 'Folie {n} von {all}', allSlides: 'Alle Folien', loading: 'Folien werden vorbereitet', shortcuts: 'Tastenkürzel',
    fullscreen: 'Vollbild (F)', prev: 'Vorherige Folie', next: 'Nächste Folie', about: 'ca.', then: 'Weiter', end: 'Ende',
    help: [['→ ↓ Leertaste', 'nächste Folie'], ['← ↑', 'vorherige Folie'], ['Pos1 / Ende', 'erste / letzte Folie'], ['Zahl + Enter', 'zu Folie springen'], ['F', 'Vollbild'], ['R', 'Effekte dieser Folie wiederholen'], ['N', 'Notizen ein/aus'],
      ['P', 'Referentenansicht (zweites Fenster)'], ['K', 'Karteikarten drucken'], ['B', 'Bildschirm schwarz'], ['Strg + P', 'Drucken / PDF, eine Folie pro Seite']],
    presenterHint: 'Referentenansicht: am Laptop Win + P auf „Erweitern“ stellen, P drücken, das Folienfenster auf den Beamer ziehen und dort F drücken.',
    popupBlocked: 'Das Fenster wurde blockiert. Bitte Pop-ups für diese Datei erlauben und <kbd>P</kbd> erneut drücken.', presenterOpen: 'Referentenansicht geöffnet. Dieses Fenster auf den Beamer ziehen und dort <kbd>F</kbd> drücken.',
    jump: 'Springe zu Folie <kbd>{n}</kbd> … Enter', keysHint: '<kbd>F</kbd> Vollbild · <kbd>R</kbd> Effekt wiederholen · <kbd>N</kbd> Notizen · <kbd>P</kbd> Referentenansicht · <kbd>K</kbd> Karteikarten · <kbd>?</kbd> Hilfe',
    presenter: 'Referentenansicht', current: 'Aktuelle Folie', upNext: 'Als Nächstes', goal: 'Ziel {goal}, höchstens {max} · diese Folie ca.', timerStart: 'Timer starten', timerRuns: 'Läuft', timerReset: 'Zurücksetzen',
    black: 'Schwarz', showSlide: 'Bild zeigen', connected: 'mit dem Folienfenster verbunden', notConnected: 'kein Folienfenster verbunden: Präsentation öffnen und dort P drücken',
  },
};
