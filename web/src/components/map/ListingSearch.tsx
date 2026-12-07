import { useNavigate } from "@tanstack/react-router";
import { SearchIcon, XIcon } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Card } from "#/components/ui/card";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import {
	LISTING_SEARCH_MIN_LENGTH,
	type ListingSearchResult,
} from "#/lib/listing-search";
import { sourceColor } from "#/lib/source-colors";
import { cn } from "#/lib/utils";
import { formatPln } from "./listing-popup";

const DEBOUNCE_MS = 250;

type SearchState =
	| { status: "idle" }
	| { status: "loading" }
	| { status: "error" }
	| { status: "ready"; results: ListingSearchResult[] };

function hasLocation(result: ListingSearchResult): boolean {
	return result.lat !== null && result.lng !== null;
}

function locationLabel(result: ListingSearchResult): string {
	const place = result.street ?? result.district ?? result.addressText;
	return [result.city, place].filter(Boolean).join(" · ");
}

/**
 * Offer search box for the map: finds listings anywhere in Poland by title,
 * id, address or parcel id and navigates to `/map?listing=<id>`, which flies
 * to the offer and opens its popup.
 */
export default function ListingSearch() {
	const navigate = useNavigate();
	const listId = useId();
	const containerRef = useRef<HTMLDivElement>(null);
	const abortRef = useRef<AbortController | null>(null);
	const [query, setQuery] = useState("");
	const [open, setOpen] = useState(false);
	const [activeIndex, setActiveIndex] = useState(-1);
	const [state, setState] = useState<SearchState>({ status: "idle" });

	const trimmed = query.trim();
	const showPanel = open && trimmed.length >= LISTING_SEARCH_MIN_LENGTH;
	const results = state.status === "ready" ? state.results : [];

	useEffect(() => {
		if (trimmed.length < LISTING_SEARCH_MIN_LENGTH) {
			setState({ status: "idle" });
			return;
		}
		setState({ status: "loading" });
		const timer = window.setTimeout(() => {
			abortRef.current?.abort();
			const controller = new AbortController();
			abortRef.current = controller;
			fetch(`/api/listings/search?q=${encodeURIComponent(trimmed)}`, {
				signal: controller.signal,
				headers: { Accept: "application/json" },
			})
				.then(async (response) => {
					if (!response.ok) throw new Error(`HTTP ${response.status}`);
					return (await response.json()) as {
						results: ListingSearchResult[];
					};
				})
				.then((payload) => {
					if (controller.signal.aborted) return;
					setState({ status: "ready", results: payload.results });
					setActiveIndex(payload.results.length > 0 ? 0 : -1);
				})
				.catch((reason: unknown) => {
					if (controller.signal.aborted) return;
					if (reason instanceof DOMException && reason.name === "AbortError") {
						return;
					}
					setState({ status: "error" });
				});
		}, DEBOUNCE_MS);
		return () => {
			window.clearTimeout(timer);
			abortRef.current?.abort();
		};
	}, [trimmed]);

	useEffect(() => {
		if (!open) return;
		const onPointerDown = (event: PointerEvent) => {
			if (!containerRef.current?.contains(event.target as Node)) {
				setOpen(false);
			}
		};
		document.addEventListener("pointerdown", onPointerDown);
		return () => document.removeEventListener("pointerdown", onPointerDown);
	}, [open]);

	const select = (result: ListingSearchResult) => {
		if (!hasLocation(result)) return;
		setOpen(false);
		setActiveIndex(-1);
		void navigate({ to: "/map", search: { listing: result.id } });
	};

	const onKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
		if (!showPanel) return;
		if (event.key === "ArrowDown") {
			event.preventDefault();
			setActiveIndex((index) => Math.min(index + 1, results.length - 1));
		} else if (event.key === "ArrowUp") {
			event.preventDefault();
			setActiveIndex((index) => Math.max(index - 1, 0));
		} else if (event.key === "Enter") {
			const result = results[activeIndex];
			if (result) {
				event.preventDefault();
				select(result);
			}
		} else if (event.key === "Escape") {
			event.preventDefault();
			setOpen(false);
		}
	};

	const activeId =
		activeIndex >= 0 && results[activeIndex]
			? `${listId}-option-${results[activeIndex].id}`
			: undefined;

	return (
		<div
			ref={containerRef}
			className="pointer-events-auto relative w-full md:w-80"
		>
			<div className="relative">
				<SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
				<Input
					type="search"
					role="combobox"
					aria-label="Szukaj ofert po tytule, ID, adresie lub działce"
					aria-autocomplete="list"
					aria-expanded={showPanel}
					aria-controls={showPanel ? listId : undefined}
					aria-activedescendant={activeId}
					autoComplete="off"
					spellCheck={false}
					placeholder="Szukaj: tytuł, ID, adres, działka…"
					value={query}
					onChange={(event) => {
						setQuery(event.target.value);
						setOpen(
							event.target.value.trim().length >= LISTING_SEARCH_MIN_LENGTH,
						);
					}}
					onFocus={() => {
						if (trimmed.length >= LISTING_SEARCH_MIN_LENGTH) setOpen(true);
					}}
					onKeyDown={onKeyDown}
					className="bg-card/95 pr-9 pl-9 backdrop-blur [&::-webkit-search-cancel-button]:hidden [&::-webkit-search-decoration]:hidden"
				/>
				{query && (
					<Button
						type="button"
						variant="ghost"
						size="icon-sm"
						className="absolute top-1/2 right-1 -translate-y-1/2"
						aria-label="Wyczyść wyszukiwanie"
						onClick={() => {
							abortRef.current?.abort();
							setQuery("");
							setOpen(false);
							setActiveIndex(-1);
							setState({ status: "idle" });
						}}
					>
						<XIcon />
					</Button>
				)}
			</div>
			{showPanel && (
				<Card
					id={listId}
					role="listbox"
					aria-label="Wyniki wyszukiwania ofert"
					className="pointer-events-auto absolute inset-x-0 top-[calc(100%+0.35rem)] z-30 max-h-[min(24rem,50dvh)] gap-0 overflow-y-auto overscroll-contain py-1 shadow-lg"
				>
					{state.status === "loading" && (
						<div className="flex items-center gap-2 px-3 py-2 text-sm text-muted-foreground">
							<Spinner />
							Szukam…
						</div>
					)}
					{state.status === "error" && (
						<div className="px-3 py-2 text-sm text-muted-foreground">
							Nie udało się wyszukać. Spróbuj ponownie.
						</div>
					)}
					{state.status === "ready" && results.length === 0 && (
						<div className="px-3 py-2 text-sm text-muted-foreground">
							Brak wyników dla „{trimmed}”.
						</div>
					)}
					{results.map((result, index) => {
						const located = hasLocation(result);
						const place = locationLabel(result);
						return (
							<button
								key={result.id}
								type="button"
								role="option"
								id={`${listId}-option-${result.id}`}
								aria-selected={index === activeIndex}
								disabled={!located}
								title={located ? undefined : "Oferta bez lokalizacji"}
								onMouseEnter={() => setActiveIndex(index)}
								onClick={() => select(result)}
								className={cn(
									"flex w-full flex-col gap-0.5 px-3 py-2 text-left text-sm transition-colors",
									index === activeIndex && "bg-accent",
									!located && "opacity-60",
								)}
							>
								<span className="flex items-center gap-2">
									<span
										className="size-2 shrink-0 rounded-full"
										style={{ backgroundColor: sourceColor(result.sourceId) }}
									/>
									<span className="min-w-0 flex-1 truncate font-medium">
										{result.title ?? `Oferta #${result.id}`}
									</span>
									{result.pricePln !== null && (
										<span className="shrink-0 font-mono text-xs tabular-nums text-muted-foreground">
											{formatPln(result.pricePln)}
										</span>
									)}
								</span>
								<span className="flex items-center gap-2 pl-4 text-xs text-muted-foreground">
									<span className="shrink-0">#{result.id}</span>
									<span className="truncate">{result.externalId}</span>
									<span className="ml-auto shrink-0">{result.sourceLabel}</span>
								</span>
								{(place || result.parcelId || !located) && (
									<span className="flex items-center gap-2 pl-4 text-xs text-muted-foreground">
										{place && <span className="truncate">{place}</span>}
										{result.parcelId && (
											<span className="shrink-0 font-mono text-[11px]">
												działka {result.parcelId}
											</span>
										)}
										{!located && (
											<Badge variant="outline" className="ml-auto shrink-0">
												brak lokalizacji
											</Badge>
										)}
									</span>
								)}
							</button>
						);
					})}
				</Card>
			)}
		</div>
	);
}
