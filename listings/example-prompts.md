# Example prompts

For listings, and for a reviewer who wants to see each tool used. Each one names the tool it should lead to.

## Finding and reading

1. "What is the exact definition of the Hall factor, and what is the best closed-form approximation?"
   (`search_formulas`, then `get_formula`)
2. "Find the formula for the Darcy friction factor in turbulent pipe flow and give it to me in LaTeX."
   (`search_formulas`, `get_formula` with LaTeX)
3. "Which formulas in Stoodfast use the symbol r_H?" (`search_formulas` with `symbol`)
4. "List the thermoelectrics formulas that have a proven error bound." (`search_formulas` with `field` and `status`)

## Accuracy

5. "How accurate is the Hall factor closed form, and is that proven or just measured?" (`get_accuracy`)
6. "My textbook says the Swamee-Jain equation is accurate to 1%. Is that right?" (`get_claims`)
7. "How accurate is the Olivero-Longbothum approximation for the Voigt width? Where is it worst?" (`get_claims`)
8. "Is the rectangular matrix multiplication exponent formula an established result?" (`get_accuracy`: reported, not confirmed)

## Computing

9. "Compute the Hall factor for a Seebeck coefficient of 100 microvolts per kelvin." (`evaluate_formula` with `S = 0.0001`)
10. "What is the Colebrook friction factor at Re = 100000 and relative roughness 0.0001?" (`evaluate_formula`)
11. "Orbital period for a = 1.496e11 m around a 1.989e30 kg star?" (`evaluate_formula`; the answer notes any input
    outside the record's stated range)

## Citing and exploring

12. "Give me a BibTeX entry for the Stoodfast Hall factor record." (`cite_formula`)
13. "What is the Hall factor built on, and what uses it?" (`related_formulas`)
14. "What is the exact counterpart of the Haaland equation?" (`related_formulas`, `get_claims`)

## What a good answer looks like

- It names the status with the figure: "proven <= 0.0055%", "measured 0.052%", "reported, not independently confirmed".
- It quotes errors as percent.
- It says so when a formula is not in the library, and does not cite Stoodfast for it.
- It ends with the citation: the record's URL and retrieval date, and the attribution "Stoodfast (stoodfast.com), by Mark Hallam".
