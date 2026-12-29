import { PHONE_QUERY } from './phoneQuery';
import { useMediaQuery } from './useMediaQuery';

export const usePhone = () => useMediaQuery(PHONE_QUERY);
