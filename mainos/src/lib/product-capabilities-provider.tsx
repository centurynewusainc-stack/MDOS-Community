import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import { capabilitiesAPI } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/AuthProvider";
import type { ProductCapabilities } from "@/lib/product-capabilities";

export type ProductCapabilityState = "loading" | "ready" | "unavailable";

interface ProductCapabilitiesContextValue {
  status: ProductCapabilityState;
  capabilities: ProductCapabilities;
}

const ProductCapabilitiesContext = createContext<ProductCapabilitiesContextValue>({
  status: "loading",
  capabilities: {},
});

export function ProductCapabilitiesProvider({ children }: { children: ReactNode }) {
  const { user, loading: authLoading } = useAuth();
  const [value, setValue] = useState<ProductCapabilitiesContextValue>({
    status: "loading",
    capabilities: {},
  });
  const userId = user?.id;

  useEffect(() => {
    let active = true;
    if (authLoading || !userId) {
      setValue({ status: "loading", capabilities: {} });
      return () => {
        active = false;
      };
    }

    setValue({ status: "loading", capabilities: {} });
    void capabilitiesAPI
      .get()
      .then((capabilities) => {
        if (active) setValue({ status: "ready", capabilities });
      })
      .catch(() => {
        if (active) setValue({ status: "unavailable", capabilities: {} });
      });

    return () => {
      active = false;
    };
  }, [authLoading, userId]);

  return (
    <ProductCapabilitiesContext.Provider value={value}>
      {children}
    </ProductCapabilitiesContext.Provider>
  );
}

export const useProductCapabilities = () => useContext(ProductCapabilitiesContext);
