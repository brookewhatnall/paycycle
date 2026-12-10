"use strict";
// Lets `node --test tests/` work on Node 22+, which treats a directory argument as a module path.
// CI runs `node --test tests/*.test.js` directly.
require("./budget-ui.test.js");
