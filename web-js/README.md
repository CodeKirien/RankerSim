# RankerSim: browser version

The whole game runs inside the web page (plain JavaScript, no server, no build
step), so it can go on itch.io as an HTML game and later be wrapped as a phone app.

**Play on your computer:** double-click `play.bat` (Windows) or run `./play.sh`
(Mac/Linux). It opens the game in your browser. Browsers won't run it straight
from the file, which is why the launcher starts a tiny local web server.

**Phone:** hold the phone sideways. The layout switches to a phone layout with
the party on the left, square menu buttons at the bottom left, and big buttons
to tap.

**Saves** are kept in the browser. The **Files** button downloads a save as a
file, or uploads one into a slot (saves from the Python version work too).

**Tests:** `node --test tests/*.test.js` (Node 22). The cross-check tests play
the same seeded games in the Python version and here and compare every line.
