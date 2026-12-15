// One action of the package against the fixture site, printed as JSON: the source of the sample outputs in the
// READMEs (scripts/check_readme_samples.py). Usage: node scripts/sample.ts <action> '<json arguments>'
import { fixtureLibrary } from "../test/helpers.ts";

const [action, args] = [process.argv[2], JSON.parse(process.argv[3] ?? "{}")];
const { lib } = fixtureLibrary();
console.log(JSON.stringify(await lib.run(action, args), null, 2));
