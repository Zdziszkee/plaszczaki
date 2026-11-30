import { ChevronDownIcon } from "lucide-react";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "#/components/ui/collapsible";
import {
	type ListingCenterCity,
	type ListingFact,
	listingDistanceFacts,
	listingPrimaryFacts,
	listingSecondaryFacts,
} from "#/lib/listing-facts";
import type { ListingRecord } from "#/lib/listing-types";

function FactGrid({ facts }: { facts: ListingFact[] }) {
	return (
		<dl className="grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-2">
			{facts.map((fact) => (
				<div key={fact.label} className="flex min-w-0 flex-col">
					<dt className="text-[10px] uppercase tracking-[0.08em] text-muted-foreground">
						{fact.label}
					</dt>
					<dd className="text-xs leading-5 text-foreground">
						{fact.value}
						{fact.detail ? (
							<span className="text-muted-foreground"> · {fact.detail}</span>
						) : null}
					</dd>
				</div>
			))}
		</dl>
	);
}

export default function ListingFacts({
	listing,
	distanceKm,
	centerCity,
}: {
	listing: ListingRecord;
	distanceKm: number | null;
	centerCity: ListingCenterCity | null;
}) {
	const distances = listingDistanceFacts(listing, distanceKm, centerCity);
	const primary = listingPrimaryFacts(listing);
	const secondary = listingSecondaryFacts(listing);
	return (
		<div className="flex flex-col gap-4 border-t pt-3">
			<section className="flex flex-col gap-2">
				<div className="flex items-baseline justify-between gap-3">
					<h3 className="text-xs font-semibold">Odległości</h3>
					<span className="text-[10px] text-muted-foreground">
						w linii prostej
					</span>
				</div>
				<FactGrid facts={distances} />
			</section>

			<section className="flex flex-col gap-2">
				<h3 className="text-xs font-semibold">Atrybuty</h3>
				<FactGrid facts={primary} />
				{secondary.length > 0 && (
					<Collapsible className="group">
						<CollapsibleTrigger className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground">
							Więcej atrybutów
							<ChevronDownIcon className="size-3 transition-transform group-data-[state=open]:rotate-180 motion-reduce:transition-none" />
						</CollapsibleTrigger>
						<CollapsibleContent className="pt-2">
							<FactGrid facts={secondary} />
						</CollapsibleContent>
					</Collapsible>
				)}
			</section>
		</div>
	);
}
