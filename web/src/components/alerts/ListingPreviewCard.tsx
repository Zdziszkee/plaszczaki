import { Link } from "@tanstack/react-router";
import {
	BuildingIcon,
	ExternalLinkIcon,
	HouseIcon,
	LandPlotIcon,
	MapPinIcon,
} from "lucide-react";
import { Badge } from "#/components/ui/badge";
import {
	formatAreaAr,
	formatPricePerAr,
	plotAreaM2,
} from "#/lib/listing-format";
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
	showSourceLink = true,
}: {
	listing: ListingPreview;
	className?: string;
	/** The inbox renders its own source button, so it hides this inline link. */
	showSourceLink?: boolean;
}) {
	const location = [listing.street, listing.district, listing.city]
		.filter(Boolean)
		.join(" · ");
	const isPlot = listing.propertyType === "plot";
	const area = isPlot ? plotAreaM2(listing) : listing.areaM2;
	const price = listing.pricePln ?? listing.rentPln;
	// Plots are quoted per ar; rent/lease prices are per month, so the
	// per-ar rate only applies to the sale/auction price.
	const pricePerAr = isPlot ? formatPricePerAr(listing.pricePln, area) : null;
	const propertyLabel =
		PROPERTY_LABELS[listing.propertyType] ?? listing.propertyType;
	const title = listing.title ?? "Oferta nieruchomości";

	return (
		<div
			className={cn(
				"group relative flex gap-3 rounded-lg border border-border/70 bg-card/60 p-3 transition-colors hover:border-primary/40 hover:bg-accent/30 focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50",
				className,
			)}
		>
			<Link
				to="/map"
				search={{ listing: listing.id }}
				aria-label={`Pokaż na mapie: ${title}`}
				className="absolute inset-0 z-10 rounded-lg focus-visible:outline-none"
			>
				<span className="sr-only">Pokaż na mapie</span>
			</Link>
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
				<p className="line-clamp-2 text-sm leading-5 font-medium">{title}</p>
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
						{pricePerAr !== null ? (
							<span className="ml-1.5 font-normal text-muted-foreground">
								({pricePerAr})
							</span>
						) : null}
					</span>
					<span className="text-muted-foreground">
						{area !== null
							? isPlot
								? formatAreaAr(area)
								: formatArea(area)
							: null}
						{area !== null && listing.rooms !== null ? " · " : null}
						{listing.rooms !== null ? `${listing.rooms} pok.` : null}
					</span>
				</div>
				<div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
					<span className="font-mono text-[9px] uppercase tracking-[0.12em] text-muted-foreground">
						{listing.sourceLabel ?? listing.sourceId}
					</span>
					{showSourceLink && (
						<a
							href={listing.url}
							target="_blank"
							rel="noreferrer"
							className="relative z-20 inline-flex items-center gap-1 font-mono text-[9px] uppercase tracking-[0.12em] text-foreground underline-offset-4 hover:underline"
						>
							<ExternalLinkIcon className="size-3" aria-hidden />
							Otwórz ofertę
						</a>
					)}
				</div>
			</div>
		</div>
	);
}
