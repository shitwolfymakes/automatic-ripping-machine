import type { ProviderView } from '$lib/types/api.gen';
import providers from './metadata-providers.json';

// GET /api/metadata/providers as the backend answers it (a backend test keeps the JSON in step with the registry).
export const METADATA_PROVIDERS = providers as ProviderView[];
