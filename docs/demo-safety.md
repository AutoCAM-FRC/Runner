# Demo safety changes

Install this runner together with the matching WebUI changes. The job protocol now requires an explicit job ID, claim token and heartbeat. Existing plate previews must be arranged again before generating CAM.

Supported plate geometry is one closed solid per STEP file with a flat base, vertical walls and single-sided pockets/through holes. Measured model thickness must match the category within 0.002 in, and actual stock must be at least as thick as the model. Assemblies, multiple solids, backside pockets, angled holes, chamfers and freeform faces stop with an error. Packing uses conservative bounding rectangles, a 0.5 in border and 0.26 in gap on one sheet. CAM reuses that exact preview and checks its source-file hashes. The entered sheet dimensions and thickness are represented by a stock solid in Fusion.

Straight rectangular hollow tubes are classified from inside/outside wall planes rather than assumed one/two-inch dimensions. Complex/split walls and unsupported curved surfaces stop with an error. Tube wall machining depth is measured and each face has a separate setup.

Tool libraries must still be associated with the selected machine/material. Specific tool GUIDs must exist. A material-named preset is required, or a single default preset on a tool explicitly named for that material. An ambiguous tool such as `NotCorrect!` is rejected. Operation feeds are updated as well as the embedded tool preset. Pocket paths use the smallest selected end mill without rest-stock dependencies and without unremoved finishing allowances. Cutter comparisons normalize inch and metric dimensions.

Outputs are for review. Generation time is bounded; invalid, missing, errored or warning-bearing cutting paths stop export. Empty template drills without matching holes can be suppressed. Each exported program has a unique filename and a SHA-256 manifest. The ZIP includes `review.f3d`. A failed post or missing output cannot mark a job successful. Jobs use a new disposable Fusion document and restore the previously active document.

These checks do not validate physical stock, tool installation, fixture clearance, work offsets, post suitability, collisions, holding tabs or the actual machine. Open `review.f3d`, inspect every setup, simulate with the real machine/fixtures and review the posted code before cutting. The software does not send programs to a machine.
