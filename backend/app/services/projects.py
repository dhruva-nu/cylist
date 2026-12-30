"""Projects and their membership.

Project lookups accept either a UUID or a project key, so an agent can address
``/projects/ATL`` without first resolving an id.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete as sql_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import Principal
from app.core.clock import now
from app.core.errors import ConflictError, NotFoundError, Reason, UnprocessableRequestError
from app.core.palette import colour_for
from app.db import flush_or_refuse, lock_row
from app.models.person import Person, PersonKind
from app.models.project import Project, ProjectMember
from app.services import blobs, columns, files, people, permissions, roles
from app.services.commands.projects import ProjectCreate, ProjectUpdate
from app.services.paging import PageRequest, Window, keyset


async def create(session: AsyncSession, data: ProjectCreate, *, creator_id: UUID | None) -> Project:
    """Start a new project, board and file tree included.

    The starter columns and the root folder are part of creating a project
    rather than separate steps. A board with no columns cannot hold a task and
    a tree with no root cannot hold a file, so in both cases there would be
    nothing useful to do with the project until someone had run a setup step
    whose outcome was never in doubt.

    Whoever started it joins it for the same reason: the first task needs an
    assignee, and it is never a surprise that the person who created the
    project is on it. That is the caller now rather than a single flagged
    person, which is the whole difference multiple users make here — two
    people each get their own name on the projects they start.

    They are also its admin. A project is seeded with the one role Cylist
    makes — see :func:`app.services.roles.seed_admin` — and the creator wears
    it, because "these roles are created by whoever creates the project" is
    not a rule anybody can follow if the project starts with nobody able to.

    And it starts open: everybody on it may do everything until its admin says
    otherwise, which is what :func:`app.services.permissions.seed` writes. A
    board that permitted nothing until somebody ticked boxes would make
    creating one a two-step job, and would answer decision 4 differently from
    the way Cylist has answered it since the start.

    The agent joins too, with no role. A board only assigns work to its own
    members, so an agent that had to be added by hand before it could be given
    a card would be a directory entry that did nothing until somebody found the
    People screen. It is an ordinary member once it is there: drop it from the
    project and the board simply stops handing work to machines.

    Args:
        creator_id: Who is starting it, and so the project's first member and
            first admin. ``None`` for the bootstrap session, which has no
            person yet; the project is created with the admin role and nobody
            in it, and the first person added to it takes the role — see
            :func:`app.services.roles.fill_admin_vacancy`.

    Raises:
        ConflictError: if the key is already taken.
    """
    project = Project(
        key=data.key,
        name=data.name,
        description=data.description,
        colour=data.colour or colour_for(data.key),
    )
    session.add(project)
    await _flush_claiming_key(session, project.key)

    await columns.seed(session, project)
    await files.seed_root(session, project)
    admin = await roles.seed_admin(session, project)
    await permissions.seed(session, project)

    if creator_id is not None:
        session.add(ProjectMember(project_id=project.id, person_id=creator_id, role_id=admin.id))
        await session.flush()

    agent = await people.ensure_agent(session)
    if not agent.is_archived and agent.id != creator_id:
        session.add(ProjectMember(project_id=project.id, person_id=agent.id))
        await session.flush()

    # `members` is only populated by a SELECT, and a just-inserted row has not
    # had one. Load it now so callers can read it without lazy IO.
    await session.refresh(project, ["members"])
    return project


async def _flush_claiming_key(session: AsyncSession, key: str) -> None:
    """Write a project whose key may already be taken, saying so if it is.

    The unique index is what decides — a check beforehand would race another
    request creating the same key — so the refusal is the index's, reworded
    from a constraint name into a sentence about the key.

    Raises:
        ConflictError: if another project already has the key.
    """
    await flush_or_refuse(
        session,
        ConflictError(
            f"The key {key} is already used by another project.",
            details={"key": key},
            reason=Reason.KEY_TAKEN,
        ),
    )


def require_confirmation(project: Project, confirm: str) -> None:
    """Refuse to delete a project unless the caller has named it.

    Raises:
        UnprocessableRequestError: if ``confirm`` is not the project's key.
    """
    if confirm.strip().upper() != project.key:
        raise UnprocessableRequestError(
            f"Name the project to delete it: confirm must be {project.key}.",
            details={"project_key": project.key},
        )


async def resolve(session: AsyncSession, reference: str) -> Project:
    """Look a project up by id or by key.

    Args:
        reference: A UUID, or a project key such as ``ATL`` (case-insensitive).

    Raises:
        NotFoundError: if nothing matches.
    """
    try:
        statement = select(Project).where(Project.id == UUID(reference))
    except ValueError:
        statement = select(Project).where(Project.key == reference.upper())

    project = await session.scalar(statement)
    if project is None:
        raise NotFoundError(f"No project matching {reference!r}.")
    return project


async def resolve_reachable(session: AsyncSession, reference: str, principal: Principal) -> Project:
    """:func:`resolve`, for a caller who has to be on the project to see it.

    A project the caller is not a member of is refused in exactly the words a
    project that does not exist is, so the refusal cannot be used to learn
    which keys are taken.

    Raises:
        NotFoundError: if nothing matches, or the caller is not on it.
    """
    project = await resolve(session, reference)
    await require_reachable(
        session, project.id, principal, NotFoundError(f"No project matching {reference!r}.")
    )
    return project


async def require_reachable(
    session: AsyncSession, project_id: UUID, principal: Principal, refusal: NotFoundError
) -> None:
    """Refuse a caller who is not on the project, as though it were not there.

    A person sees the projects they have been added to and no others: the
    list, the board, and everything filed under it — cards, docs, files, the
    vault. Every path that reaches a project, by its key or by a row on it,
    asks this, and an API token is held to it the same way because it acts as
    whoever minted it.

    ``refusal`` is the caller's own "no such thing" error, so a card on a
    project you are not on reads exactly like a card that does not exist.

    The bootstrap session is the one exception. It is nobody — the deployment
    owner signing in before any account exists — so it is on no project, and
    it is what has to add the first person to one. Any other credential with
    nobody behind it reaches nothing (CYLIST-119): see
    :func:`app.services.people.is_bootstrap`.

    A credential minted for an agent run is narrower than its person: it
    reaches the run's own project and no other they are on.

    Raises:
        NotFoundError: ``refusal``, if the caller may not see the project.
    """
    if principal.person_id is None:
        if await people.is_bootstrap(session, principal):
            return
        raise refusal
    if principal.project_id not in (None, project_id):
        raise refusal
    if not await is_member(session, project_id, principal.person_id):
        raise refusal


async def reachable_ids(session: AsyncSession, principal: Principal) -> list[UUID] | None:
    """The ids of every project this caller may see, or ``None`` for all of them.

    ``None`` only for the bootstrap session — see :func:`require_reachable` —
    and an empty list for any other credential with nobody behind it.
    """
    if principal.person_id is None:
        return None if await people.is_bootstrap(session, principal) else []
    mine = select(ProjectMember.project_id).where(ProjectMember.person_id == principal.person_id)
    if principal.project_id is not None:
        mine = mine.where(ProjectMember.project_id == principal.project_id)
    return list(await session.scalars(mine))


async def list_projects(
    session: AsyncSession,
    principal: Principal,
    page: PageRequest,
    *,
    include_archived: bool = False,
) -> Window[Project]:
    """Return a page of the projects this caller is on, newest first."""
    statement = select(Project)
    reachable = await reachable_ids(session, principal)
    if reachable is not None:
        statement = statement.where(Project.id.in_(reachable))
    if not include_archived:
        statement = statement.where(Project.archived_at.is_(None))
    return await keyset(
        session, statement, keys=(Project.created_at, Project.id), page=page, descending=True
    )


async def update(session: AsyncSession, project: Project, data: ProjectUpdate) -> Project:
    """Apply a partial update.

    A new name reaches the root folder too — it stands for the project, so a
    tree headed by the old name would be describing something that no longer
    exists.
    """
    fields = data.model_dump(exclude_unset=True, exclude={"archived"})
    for field, value in fields.items():
        setattr(project, field, value)

    if data.archived is not None:
        project.archived_at = now() if data.archived else None

    await _flush_claiming_key(session, project.key)

    if fields.get("name") is not None:
        await files.rename_root(session, project)

    # `members` is only populated by a SELECT, and a just-inserted row has not
    # had one. Load it now so callers can read it without lazy IO.
    await session.refresh(project, ["members"])
    return project


async def delete(session: AsyncSession, project: Project) -> None:
    """Destroy a project and everything filed under it.

    The rows go in one statement. Every table that belongs to a project holds
    an ``ON DELETE CASCADE`` to it, so its board and the cards on it, their
    comments and checklists, the folders, the docs, the vault, the roles and
    the permission grid all leave with the row that owns them. The audit log is
    the deliberate exception — ``activity.project_id`` is nulled rather than
    cascaded, so the record of what happened outlives the project it happened
    on, which is the whole point of having one.

    What the database cannot do is the bytes. Uploaded content is shared
    between every row holding the same bytes, so which blobs this project was
    the last to refer to is only knowable once its rows are gone — hence two
    steps in this order, for the reason :func:`app.services.blobs.collect_garbage`
    gives: an unreferenced file on disk is harmless, a row promising content
    that is no longer there is not.

    Archiving is the reversible answer and stays where it was. This one is
    not reversible, which is why its endpoint asks the caller to name the
    project before it runs.
    """
    blob_ids = await blobs.ids_on_project(session, project.id)
    await session.delete(project)
    await session.flush()
    await blobs.collect_garbage(session, blob_ids)


@dataclass(frozen=True)
class MembershipChange:
    """What one membership save did, for the router to report and to log.

    Who joined and who left are worked out here because only the diff knows
    them, and the audit line is worth more naming people than counting them:
    "set the membership to 4 people" says nothing about who was taken off.
    """

    members: list[Person]
    joined: list[Person]
    left: list[Person]
    promoted: Person | None


async def set_members(
    session: AsyncSession,
    project: Project,
    person_ids: list[UUID],
    *,
    fill_vacancy: bool,
) -> MembershipChange:
    """Replace the project's membership with exactly these people.

    A diff rather than a rewrite. The obvious implementation — delete every
    row, insert the new list — was fine while a membership row held nothing
    but the two ids it joined; now that it also holds a role, that would throw
    everyone's role away on every save, and the CLI's ``projects members
    --add`` reads the list, appends one name and PUTs the whole thing back.
    So the rows that survive are left exactly where they are.

    Whether this caller may take an admin off the project is the router's
    question, not this one's (CYLIST-116). What is decided here is only what
    happens once the project has no admin: with ``fill_vacancy`` the role
    passes to whoever has been on the board longest — see
    :func:`app.services.roles.fill_admin_vacancy` — and without it the role is
    left unworn. A promotion is authority being handed out, so it happens only
    on a save made by somebody who could have handed it out themselves.

    Raises:
        UnprocessableRequestError: if any id is not in the directory, or names
            someone who has been archived.
    """
    people = await _load_people(session, person_ids)

    # Two saves of the list at the same moment would each diff against the
    # rows from before the other, and both insert the person they both added —
    # the second on the first's key, as a 500. Locking the project makes them
    # take turns, so the second diffs against what the first wrote.
    await lock_row(session, Project, project.id)

    wanted = set(person_ids)
    current = set(
        await session.scalars(
            select(ProjectMember.person_id).where(ProjectMember.project_id == project.id)
        )
    )

    leaving = current - wanted
    left: list[Person] = []
    if leaving:
        left = list(
            await session.scalars(
                select(Person).where(Person.id.in_(leaving)).order_by(Person.name)
            )
        )
        await session.execute(
            sql_delete(ProjectMember).where(
                ProjectMember.project_id == project.id,
                ProjectMember.person_id.in_(leaving),
            )
        )

    joined = [person for person in people if person.id not in current]
    session.add_all(ProjectMember(project_id=project.id, person_id=person.id) for person in joined)
    await session.flush()

    promoted = await roles.fill_admin_vacancy(session, project) if fill_vacancy else None

    # The relationship was loaded before the change; drop it so the next read
    # reflects what we just wrote.
    await session.refresh(project, ["members"])
    return MembershipChange(members=people, joined=joined, left=left, promoted=promoted)


async def _load_people(session: AsyncSession, person_ids: list[UUID]) -> list[Person]:
    if not person_ids:
        return []

    found = {
        person.id: person
        for person in await session.scalars(select(Person).where(Person.id.in_(person_ids)))
    }

    missing = [str(person_id) for person_id in person_ids if person_id not in found]
    if missing:
        raise UnprocessableRequestError(
            "Those people are not in the directory.", details={"unknown_person_ids": missing}
        )

    archived = [str(person.id) for person in found.values() if person.is_archived]
    if archived:
        raise UnprocessableRequestError(
            "Archived people cannot be added to a project.",
            details={"archived_person_ids": archived},
        )

    return [found[person_id] for person_id in person_ids]


async def require_members(
    session: AsyncSession, project_id: UUID, person_ids: list[UUID]
) -> list[Person]:
    """Check that every id names someone on this project, and return them.

    Assignees and "waiting on" tags both go through here. Membership is the
    line: naming someone who is not on the project produces a board that
    claims a person is involved when nobody has agreed that they are.

    Raises:
        UnprocessableRequestError: if any id is not a member.
    """
    if not person_ids:
        return []

    found = {
        person.id: person
        for person in await session.scalars(
            select(Person)
            .join(ProjectMember, ProjectMember.person_id == Person.id)
            .where(ProjectMember.project_id == project_id, Person.id.in_(person_ids))
        )
    }

    missing = [str(person_id) for person_id in person_ids if person_id not in found]
    if missing:
        raise UnprocessableRequestError(
            "Those people are not on this project. Add them under People first.",
            details={"non_member_person_ids": missing},
        )

    return [found[person_id] for person_id in person_ids]


async def is_member(session: AsyncSession, project_id: UUID, person_id: UUID) -> bool:
    """Whether one person is on one project.

    The same question :func:`require_members` asks, for the caller that wants
    to answer it rather than refuse over it — a default that quietly steps
    aside is not the same thing as a request that cannot be honoured.
    """
    return (
        await session.scalar(
            select(ProjectMember.person_id).where(
                ProjectMember.project_id == project_id,
                ProjectMember.person_id == person_id,
            )
        )
    ) is not None


async def member_counts(session: AsyncSession, project: Project) -> dict[PersonKind, int]:
    """Count members of each kind in one query."""
    rows = await session.execute(
        select(Person.kind, func.count())
        .join(ProjectMember, ProjectMember.person_id == Person.id)
        .where(ProjectMember.project_id == project.id)
        .group_by(Person.kind)
    )
    counts = dict.fromkeys(PersonKind, 0)
    for kind, count in rows:
        counts[kind] = count
    return counts
