// Explicit dynamic route for project item operations.
// Reuse the shared proxy so GET/POST/PUT/DELETE keep identical auth and forwarding behavior.
module.exports = require("../../[...path]");
