import { useCallback, useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import * as api from '../lib/api'
import { ApiError, type PushDevice } from '../lib/api'
import {
  canPromptInstall,
  currentSubscription,
  deviceLabel,
  isIOS,
  isStandalone,
  keyBytes,
  onInstallChange,
  promptInstall,
  pushSupported,
  swReady,
} from '../lib/pwa'

/** Perfil → "App e notificações": instalar o PWA e ligar o push neste aparelho. */
export default function AppNotifications() {
  const { refresh } = useAuth()
  const { showToast } = useToast()
  const [canInstall, setCanInstall] = useState(canPromptInstall())
  const [serverOn, setServerOn] = useState<boolean | null>(null)
  const [publicKey, setPublicKey] = useState('')
  const [devices, setDevices] = useState<PushDevice[]>([])
  const [subscribed, setSubscribed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const standalone = isStandalone()
  const ios = isIOS()
  const denied = pushSupported() && Notification.permission === 'denied'

  const load = useCallback(async () => {
    try {
      const s = await api.pushStatus()
      setServerOn(s.enabled)
      setPublicKey(s.public_key)
      setDevices(s.devices)
      setSubscribed(!!(await currentSubscription()))
    } catch {
      setServerOn(false)
    }
  }, [])

  useEffect(() => {
    load()
    const off = onInstallChange(() => setCanInstall(canPromptInstall()))
    return () => {
      off()
    }
  }, [load])

  async function enable() {
    setBusy(true)
    try {
      // Primeira coisa do toque: o iOS só aceita o pedido vindo de um gesto.
      const perm = await Notification.requestPermission()
      if (perm !== 'granted') {
        setStatus('Sem permissão, este aparelho não recebe lembretes.')
        return
      }
      const reg = await swReady
      if (!reg) throw new Error('Não foi possível preparar as notificações neste navegador.')
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(publicKey) })
      await api.pushSubscribe(sub.toJSON(), deviceLabel())
      setStatus('')
      await Promise.all([load(), refresh()])
      showToast('Notificações ativadas neste aparelho.')
    } catch (err) {
      setStatus(err instanceof Error ? err.message : 'Não foi possível ativar.')
    } finally {
      setBusy(false)
    }
  }

  async function disable() {
    setBusy(true)
    try {
      const sub = await currentSubscription()
      if (sub) {
        await api.pushUnsubscribe(sub.endpoint)
        await sub.unsubscribe()
      }
      await Promise.all([load(), refresh()])
    } finally {
      setBusy(false)
    }
  }

  async function test() {
    setBusy(true)
    try {
      const r = await api.pushTest()
      setStatus(`Teste enviado para ${r.sent} ${r.sent === 1 ? 'aparelho' : 'aparelhos'}.`)
    } catch (err) {
      setStatus(err instanceof ApiError ? err.message : 'Não foi possível enviar o teste.')
    } finally {
      setBusy(false)
    }
  }

  async function remove(id: number) {
    try {
      await api.pushRemoveDevice(id)
      await Promise.all([load(), refresh()])
    } catch (err) {
      showToast(err instanceof ApiError ? err.message : 'Não foi possível remover.')
    }
  }

  // created_at/last_ok_at vêm do backend em UTC sem sufixo (datetime.utcnow).
  const fmt = (iso: string) =>
    new Date(/Z$|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`).toLocaleString('pt-BR', {
      day: 'numeric',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    })

  let hint = ''
  if (serverOn === false) hint = 'As notificações ainda não estão ligadas no servidor.'
  else if (!pushSupported())
    hint =
      ios && !standalone
        ? 'No iPhone, as notificações funcionam com o Pulso instalado na tela de início (passos acima).'
        : 'Este navegador não suporta notificações.'
  else if (denied) hint = 'As notificações estão bloqueadas para este site. Libere nas configurações do navegador ou do aparelho.'
  else if (serverOn)
    hint = subscribed
      ? 'Este aparelho recebe os lembretes, junto com o Telegram e no mesmo ritmo.'
      : 'Este aparelho ainda não recebe lembretes.'

  const canPush = serverOn && pushSupported() && !denied

  return (
    <div className="panel mt-6 p-5" id="app">
      <div className="text-[11px] uppercase tracking-wider" style={{ color: 'var(--text-faint)' }}>
        App e notificações
      </div>

      {!standalone && (canInstall || ios) && (
        <div className="mt-3 space-y-3 text-[12px]" style={{ color: 'var(--text-dim)' }}>
          <div>Instale o Pulso neste aparelho: ele abre em tela cheia e pode avisar mesmo fechado.</div>
          {canInstall && (
            <button className="btn btn-primary" onClick={() => promptInstall()}>
              Instalar o app
            </button>
          )}
          {ios && (
            <ol className="list-decimal space-y-1 pl-5">
              <li>
                No Safari, toque em <b style={{ color: 'var(--text)' }}>Compartilhar</b> (quadrado com seta).
              </li>
              <li>
                Escolha <b style={{ color: 'var(--text)' }}>Adicionar à Tela de Início</b>.
              </li>
              <li>Abra o Pulso pelo ícone novo e volte aqui para ativar as notificações.</li>
            </ol>
          )}
        </div>
      )}

      <div className="mt-3 text-[12px]" role="status" aria-live="polite" style={{ color: 'var(--text-faint)' }}>
        {status || hint}
      </div>

      {canPush && (
        <div className="mt-3 flex flex-wrap gap-2">
          {!subscribed ? (
            <button className="btn btn-primary" disabled={busy} onClick={enable}>
              Ativar notificações neste aparelho
            </button>
          ) : (
            <>
              <button className="btn btn-ghost" disabled={busy} onClick={test}>
                Enviar teste
              </button>
              <button className="btn btn-ghost" disabled={busy} onClick={disable}>
                Desativar neste aparelho
              </button>
            </>
          )}
        </div>
      )}

      <div className="mt-5 text-[11px] uppercase tracking-wider" style={{ color: 'var(--text-faint)' }}>
        Aparelhos com notificação
      </div>
      {devices.length === 0 ? (
        <div className="mt-2 text-[12px]" style={{ color: 'var(--text-faint)' }}>
          Nenhum aparelho ainda.
        </div>
      ) : (
        <ul className="mt-2">
          {devices.map((d) => (
            <li
              key={d.id}
              className="flex items-center justify-between gap-3 border-b py-2.5 text-[12px] last:border-b-0"
              style={{ borderColor: 'var(--border)' }}
            >
              <div className="min-w-0">
                <div style={{ color: 'var(--text)' }}>📱 {d.label || 'Aparelho'}</div>
                <div style={{ color: 'var(--text-faint)' }}>
                  ativado em {fmt(d.created_at)}
                  {d.last_ok_at ? ` · último aviso ${fmt(d.last_ok_at)}` : ''}
                </div>
              </div>
              <button className="btn btn-ghost" onClick={() => remove(d.id)}>
                Remover
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
