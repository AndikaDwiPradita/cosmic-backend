// Explicit nested route for project-scoped database and SQL endpoints.
// The exact /api/projects/{id} route does not reliably cover deeper paths on Vercel.
// Delegate to the shared proxy so authentication and upstream forwarding stay identical.
module.exports = require("../../[...path]");
