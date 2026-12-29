/**
 * A portfolio's models sit together in the model list: every model a batch run creates is filed in one
 * overview folder, named after the portfolio. Without it a thousand products are a thousand loose models
 * among the person's own.
 *
 * The folder is an ordinary one of the core (engine/model_folders.py in the backend): it is made when a run
 * creates the portfolio's first model, and from then on it is the person's as much as the run's — renamed, it
 * is still the one; a model moved out of it stays out; deleting it loses no model, and the next run makes it
 * again. The orchestration only notes which folder it is. A top folder that already carries the portfolio's
 * name is taken instead of making a second one; one inside another folder is not, however it is called: names
 * repeat there, and it is somebody's "Shampoo", not this portfolio.
 *
 * When the folder is made, the models built for the portfolio before and filed nowhere go into it too, so a
 * portfolio from before this rule does not end up half inside and half outside. Which folder it is, is noted
 * before that: from then on a new name does not lose it. A run stopped in the middle of taking the earlier
 * models in writes no more of them, and takes the rest in with the next model it creates.
 *
 * Where a model sits changes nothing a model is. So nothing that goes wrong here ends a product's build: the
 * model stays where it was created and the run goes on.
 */
import type { TreeFolder } from '../../shared/folderTree'
import {
  call,
  CoreError,
  createFolder,
  fileModel,
  modelFolders,
  type ModelFolders,
  type Transport
} from './coreCalls'

const R = '/api/v1/orchestration'
const enc = encodeURIComponent

/** What the orchestration notes about a portfolio's folder (backend portfolios.py `folder`). */
interface Noted {
  name: string
  folder_id: string | null
  /** The models built for the portfolio's products so far. */
  models: string[]
}

const noted = (api: Transport, portfolioId: string): Promise<Noted> =>
  call(api, 'GET', `${R}/portfolios/${enc(portfolioId)}/folder`)

const note = (api: Transport, portfolioId: string, folderId: string): Promise<unknown> =>
  call(api, 'POST', `${R}/portfolios/${enc(portfolioId)}/folder`, { folder_id: folderId })

const plain = (name: string): string => name.trim().normalize('NFKC').toLowerCase()

/** The top folder of that name. There is at most one: the core refuses a second beside it, case aside. */
const topFolderNamed = (list: ModelFolders, name: string): TreeFolder | undefined =>
  list.folders.find((f) => !f.parent && plain(f.name) === plain(name))

/** Portfolios whose earlier models are not all in their folder yet: the run was stopped, or a request failed,
 *  in the middle. Kept while the app runs; what a restart leaves filed nowhere stays there until a person
 *  files it, or deletes the folder for the next run to make it again. */
const takingIn = new Set<string>()

/** The portfolio's folder: the noted one while it exists, else one named after the portfolio, made now. */
async function folderOf(api: Transport, portfolioId: string, halted: () => boolean): Promise<string> {
  const known = await noted(api, portfolioId)
  const list = await modelFolders(api)
  let id = list.folders.find((f) => f.id === known.folder_id)?.id
  if (!id) {
    let folder = topFolderNamed(list, known.name)
    if (!folder) {
      try {
        folder = await createFolder(api, known.name)
      } catch (e) {
        // Made in the meantime, by a person or by a run of another window: that one is it.
        if (!(e instanceof CoreError && e.code === 'folder_exists')) throw e
        folder = topFolderNamed(await modelFolders(api), known.name)
        if (!folder) throw e
      }
    }
    await note(api, portfolioId, folder.id)
    id = folder.id
    takingIn.add(portfolioId)
  }
  if (takingIn.has(portfolioId)) {
    for (const model of known.models) {
      if (model in list.of) continue
      // Possibly a thousand writes, unlike the step's own few: a run stopped now leaves the rest for later.
      if (halted()) return id
      await fileModel(api, model, id)
    }
    takingIn.delete(portfolioId)
  }
  return id
}

/** One look per portfolio at a time: a run's workers provide their models side by side, and the folder is
 *  made once. */
const lookingUp = new Map<string, Promise<string>>()

function folderInTurn(api: Transport, portfolioId: string, halted: () => boolean): Promise<string> {
  const before = lookingUp.get(portfolioId) ?? Promise.resolve('')
  const mine = before.catch(() => '').then(() => folderOf(api, portfolioId, halted))
  lookingUp.set(portfolioId, mine)
  const done = (): void => {
    if (lookingUp.get(portfolioId) === mine) lookingUp.delete(portfolioId)
  }
  mine.then(done, done)
  return mine
}

/**
 * File a model a run just created in its portfolio's folder. Safe to repeat.
 *
 * @param halted whether the run was stopped now (the mode switched off, "Stop now"). The model itself is
 *   still filed, like the rest of the step that created it; taking in the portfolio's earlier models stops.
 */
export async function fileInPortfolioFolder(
  api: Transport,
  portfolioId: string | undefined,
  database: string,
  halted: () => boolean
): Promise<void> {
  if (!portfolioId) return
  try {
    await fileModel(api, database, await folderInTurn(api, portfolioId, halted))
  } catch {
    // A refusal, a lost connection, a folder deleted this very moment: the model is where it was created, and
    // that is a complete model. What the build itself needs fails at its own next request, with its own words.
  }
}
