// The sidebar and drawer nav items, plus the rules that hide items and mark
// the active one. Pure data and functions; the layout supplies the store
// values.
import { isScreenEnabled } from '$lib/features';
import type { IconName } from '$lib/ui/icons/icon-names';

export interface NavItem {
	href: string;
	label: string;
	icon: IconName;
}

export const NAV_ITEMS: readonly NavItem[] = [
	{
		href: '/',
		label: 'Dashboard',
		icon: 'home'
	},
	{
		href: '/notifications',
		label: 'Notifications',
		icon: 'bell'
	},
	{
		href: '/logs',
		label: 'Logs',
		icon: 'logs'
	},
	{
		href: '/files',
		label: 'Files',
		icon: 'folder'
	},
	{
		href: '/transcoder',
		label: 'Transcoder',
		icon: 'transcode'
	},
	{
		href: '/settings',
		label: 'Settings',
		icon: 'gear'
	},
	{
		href: '/help',
		label: 'Help',
		icon: 'question-circle'
	}
];

export function visibleNavItems(
	items: readonly NavItem[],
	opts: { transcoderEnabled: boolean; isGuest: boolean }
): NavItem[] {
	return items
		.filter((i) => isScreenEnabled(i.href))
		.filter((i) => i.href !== '/transcoder' || opts.transcoderEnabled)
		.filter((i) => i.href !== '/settings' || !opts.isGuest);
}

export function isActive(href: string, pathname: string): boolean {
	if (href === '/') return pathname === '/';
	return pathname.startsWith(href);
}
