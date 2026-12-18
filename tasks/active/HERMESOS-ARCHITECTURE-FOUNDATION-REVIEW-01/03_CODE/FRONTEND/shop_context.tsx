'use client';

/**
 * Глобальный контекст выбранного магазина (S-OS-DASHBOARD-CANVAS, шаг 1).
 *
 * Зачем: дашборд — «Рабочий стол», а не страница. Продавец должен всегда
 * видеть, ЧЬИ данные он смотрит, и эта цифра должна уезжать в каждый запрос
 * сама — иначе при переключении магазина часть экранов показывала бы старые
 * числа, и владелец принял бы их за свои.
 *
 * Контракт селектора: значение — `shop_uid` (технический id из /api/onboarding/shops)
 * или `'all'`. Именно shop_uid: /api/dashboard/kpi ищет магазин и по числовому
 * PK, и по shop_uid, а имя магазина в БД может быть пустым.
 *
 * Выбор переживает перезагрузку страницы (localStorage) и восстанавливается
 * только если магазин всё ещё существует у пользователя — иначе молча падаем
 * в 'all', чтобы не держать в состоянии ссылку на удалённый магазин.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { fetchShops } from '@/lib/api/endpoints';
import type { Shop } from '@/lib/api/endpoints';

export const ALL_SHOPS = 'all';

/** Короткое имя магазина для селектора (топбар, палитра команд). */
export function shopLabel(shop: { shop_name: string | null; marketplace: string; shop_uid: string }): string {
  const name = (shop.shop_name || '').trim();
  const market = (shop.marketplace || '').toUpperCase();
  return name ? `${name}${market ? ` · ${market}` : ''}` : `${market || 'Магазин'} · ${shop.shop_uid.slice(0, 8)}`;
}

const STORAGE_KEY = 'hermesos_active_shop';
/** Защита от чужого/битого ключа в localStorage. */
const SHOP_RE = /^[0-9a-zA-Z-]{1,64}$/;

export interface ShopContextValue {
  /** `'all'` или `shop_uid`. */
  activeShopId: string;
  /** Магазины пользователя; пустой массив — данных нет или они ещё не пришли. */
  shops: Shop[];
  /** `false`, пока список магазинов не загрузился: до этого селектор не показываем. */
  ready: boolean;
  setActiveShopId: (shopId: string) => void;
  /** Магазин по выбранному id, `null` для `'all'`. */
  activeShop: Shop | null;
}

const ShopContext = createContext<ShopContextValue | null>(null);

/**
 * Читает сохранённый выбор.
 *
 * Читаем здесь, а не в `useState(readStoredShopId)`: рендер происходит и на
 * сервере, где нет localStorage. Гидратация — в эффекте ниже, после списка
 * магазинов: иначе сохранённый id на один кадр оказался бы валидным, но
 * неизвестным для `activeShop` и селектора.
 */
function readStoredShopId(): string {
  if (typeof window === 'undefined') return ALL_SHOPS;
  const raw = window.localStorage.getItem(STORAGE_KEY);
  return raw && SHOP_RE.test(raw) ? raw : ALL_SHOPS;
}

export function ShopProvider({ children }: { children: React.ReactNode }) {
  const [activeShopId, setActiveShopIdState] = useState<string>(ALL_SHOPS);
  const [shops, setShops] = useState<Shop[]>([]);
  const [ready, setReady] = useState(false);

  // Список магазинов — единственный источник правды о том, что у пользователя
  // вообще есть. Через fetchShops(): он идёт на /api/onboarding/shops с
  // authHeaders() и credentials — ручной fetch с токеном из localStorage
  // терял cookie-сессию и не умел refresh при 401.
  useEffect(() => {
    let alive = true;
    (async () => {
      let list: Shop[] = [];
      try {
        list = await fetchShops();
      } catch {
        list = [];
      }
      if (!alive) return;
      setShops(list);
      setReady(true);
      // Восстанавливаем выбор из localStorage — и сразу отбрасываем, если
      // такого магазина у пользователя больше нет (отключили/удалили).
      const stored = readStoredShopId();
      setActiveShopIdState(
        stored === ALL_SHOPS || list.some((s) => s.shop_uid === stored)
          ? stored
          : ALL_SHOPS
      );
    })();
    return () => {
      alive = false;
    };
  }, []);

  const setActiveShopId = useCallback((shopId: string) => {
    const value = shopId || ALL_SHOPS;
    setActiveShopIdState(value);
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY, value);
    }
  }, []);

  const value = useMemo<ShopContextValue>(() => {
    const activeShop =
      activeShopId === ALL_SHOPS
        ? null
        : shops.find((s) => s.shop_uid === activeShopId) ?? null;
    return { activeShopId, shops, ready, setActiveShopId, activeShop };
  }, [activeShopId, shops, ready, setActiveShopId]);

  return <ShopContext.Provider value={value}>{children}</ShopContext.Provider>;
}

export function useShop(): ShopContextValue {
  const ctx = useContext(ShopContext);
  if (!ctx) {
    throw new Error('useShop должен вызываться внутри <ShopProvider>');
  }
  return ctx;
}
