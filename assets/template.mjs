/**
 * Ticket:     {{KEY}}: {{SUMMARY}}
 * Scenario:   {{one or two plain sentences: what a person does and what they should see; no API names}}
 * Kind:       {{reproduce | related | regression}}
 * Hypothesis: {{related/regression only: what may go wrong here and why it is plausible (code pointer or ticket); "reported scenario" for reproduce}}
 * Channels:   {{e.g. Groovy setup -> REST action -> browser check}}
 * Setup:      {{the state the script builds: site, users and roles, content, settings it changes}}
 * Source:     qa/scenarios/{{FILE}}.json (sha {{SHA}})
 * Version:    written against {{portal version}} / {{source branch and commit}}
 *
 * Steps
 *   1.1 {{UI step, in the ticket's words}}  ->  {{goto / click / fill}}
 *   ...
 *
 * Expected (fixed): {{the correct behavior; for regression scripts, the behavior that must not change}}
 * Actual (bug):     {{the broken behavior; for regression scripts, what breaking would look like}}
 * Decided by:       {{the exact check that tells the two apart}}
 *
 * Run:    run.py {{this file}}; as a part, from a .py scenario: s.browser("{{this file}}", key=value)
 * Output: ends with one "@@RESULT <VERDICT> <reason>" line.
 * Trace:  run()'s context and every context signed in with lr.login() are traced; pass any other
 *         context to lr.trace(context, email). state({...}) for state the Publications probe cannot see.
 */

const lr = await import(process.env.LR_BROWSER_LIB);

await lr.run('{{KEY}}', async ({ page, goto, step, check, note, verdict, images, shot, params, consoleErrors, networkErrors }) => {
	step('1.1 {{UI step}}');

	// await goto('/group/guest/~/control_panel/manage?p_p_id=...');
	// await page.getByRole('button', { name: 'Publish' }).click();

	step('N. Observe');

	// const imgs = (await images(page)).filter((i) => i.visible);
	// note(`images: ${JSON.stringify(imgs)}`);
	// check('every visible image loaded', [], imgs.filter((i) => !i.ok).map((i) => i.src));
	// check('no JavaScript errors', 0, consoleErrors.length);
	// await shot(page, 'observe');
}, { locale: 'en-US' });
