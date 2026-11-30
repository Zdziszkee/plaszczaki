import { Link } from "@tanstack/react-router";
import {
	BuildingIcon,
	HouseIcon,
	LandPlotIcon,
	MapPinIcon,
} from "lucide-react";
import { Badge } from "#/components/ui/badge";
import { OFFER_LABELS, PROPERTY_LABELS } from "#/lib/listing-labels";
import type { ListingPreview } from "#/lib/listing-types";
import { cn } from "#/lib/utils";

export function formatPln(value: number | null): string {
	if (value === null) return "Cena do uzgodnienia";
	return new Intl.NumberFormat("pl-PL", {
		style: "currency",
		currency: "PLN",
		maximumFractionDigits: 0,
	}).format(value);
}

export function formatArea(value: number | null): string | null {
	return value === null ? null : `${value.toLocaleString("pl-PL")} m²`;
}

function PropertyIcon({ type }: { type: string }) {
	if (type === "house") return <HouseIcon className="size-5 opacity-60" />;
	if (type === "plot") return <LandPlotIcon className="size-5 opacity-60" />;
	return <BuildingIcon className="size-5 opacity-60" />;
}

export default function ListingPreviewCard({
	listing,
	className,
}: {
	listing: ListingPreview;
	className?: string;
}) {
	const location = [listing.street, listing.district, listing.city]
		.filter(Boolean)
		.join(" · ");
	const area =
		listing.propertyType === "plot" ? listing.landAreaM2 : listing.areaM2;
	const price = listing.pricePln ?? listing.rentPln;
	const propertyLabel =
		PROPERTY_LABELS[listing.propertyType] ?? listing.propertyType;

	return (
		<Link
			to="/map"
			search={{ listing: listing.id }}
			className={cn(
				"group flex gap-3 rounded-lg border border-border/70 bg-card/60 p-3 transition-colors hover:border-primary/40 hover:bg-accent/30 focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none",
				className,
			)}
		>
			<div className="size-20 shrink-0 overflow-hidden rounded-md bg-muted">
				{listing.image ? (
					<img
						src={listing.image}
						alt=""
						loading="lazy"
						className="size-full object-cover transition-transform duration-500 group-hover:scale-[1.04] motion-reduce:transition-none"
					/>
				) : (
					<div className="flex size-full items-center justify-center text-muted-foreground">
						<PropertyIcon type={listing.propertyType} />
					</div>
				)}
			</div>
			<div className="flex min-w-0 flex-1 flex-col gap-1.5">
				<div className="flex flex-wrap items-center gap-1.5">
					<Badge variant="secondary" className="text-[10px]">
						{propertyLabel}
					</Badge>
					<Badge variant="outline" className="text-[10px]">
						{OFFER_LABELS[listing.offerType] ?? listing.offerType}
					</Badge>
				</div>
				<p className="line-clamp-2 text-sm leading-5 font-medium">
					{listing.title ?? "Oferta nieruchomości"}
				</p>
				{location && (
					<p className="flex items-center gap-1 text-xs text-muted-foreground">
						<MapPinIcon className="size-3 shrink-0" />
						<span className="truncate">{location}</span>
					</p>
				)}
				<div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-xs">
					<span className="font-semibold text-foreground">
						{formatPln(price)}
						{listing.offerType === "rent" && price !== null ? (
							<span className="font-normal text-muted-foreground">
								{" "}
								/ mies.
							</span>
						) : null}
					</span>
					<span className="text-muted-foreground">
						{area !== null ? formatArea(area) : null}
						{area !== null && listing.rooms !== null ? " · " : null}
						{listing.rooms !== null ? `${listing.rooms} pok.` : null}
					</span>
				</div>
				<span className="font-mono text-[9px] uppercase tracking-[0.12em] text-muted-foreground">
					{listing.sourceLabel ?? listing.sourceId}
				</span>
			</div>
		</Link>
	);
}
