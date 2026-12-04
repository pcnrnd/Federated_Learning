import { useMemo } from 'react'
import { siloDisplayName } from '@/lib/siloResources'
import { useSiloStore } from '@/store/useSiloStore'

export function useSiloName() {
  const silos = useSiloStore((state) => state.silos)
  return useMemo(() => {
    const names = new Map(silos.map((silo) => [silo.serverId, silo.name]))
    return (id: string) => siloDisplayName(id, names.get(id))
  }, [silos])
}
