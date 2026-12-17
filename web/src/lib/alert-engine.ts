/**
 * Alert engine facade.
 *
 * Matching lives in `alert-match` (pure and deterministic) and the Polish
 * descriptions in `alert-describe`; this module keeps the original import
 * surface for callers and tests.
 */

export { describeAlert } from "#/lib/alert-describe";
export {
	alertConditionFields,
	listingFieldValue,
	matchesAlert,
} from "#/lib/alert-match";
