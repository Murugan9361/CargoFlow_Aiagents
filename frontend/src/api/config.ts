declare const __USE_MOCKS__: boolean
declare const __GATEWAY_URL__: string

/** The one switch between mock and real data. Set USE_MOCKS in infra/.env. */
export const USE_MOCKS: boolean = __USE_MOCKS__
export const GATEWAY_URL: string = __GATEWAY_URL__
