"""
President assignment commands for CLI.
"""
import typer
import asyncio
from rich.console import Console
from rich.table import Table
from sqlmodel import select
from sqlalchemy.orm import selectinload

from app.cli.utils import get_cli_session
from app.services import admin_service
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.enums import OrgRole
from app.exceptions import ValidationError, NotFoundError


# Create Typer app for president commands
app = typer.Typer(help="Manage organization presidents")
console = Console()


@app.command("assign")
def assign_president(
    org_id: int = typer.Option(..., "--org-id", "-o", help="Organization ID"),
    student_email: str = typer.Option(..., "--student-email", "-s", help="Student email"),
):
    """
    Assign a student as president of an organization.
    
    Example:
        admin president assign --org-id 1 --student-email jane@university.edu
    """
    async def _assign():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Get user by email
                from app.services.user_service import get_user_by_email
                user = await get_user_by_email(email=student_email, session=session)
                
                if not user:
                    console.print(f"❌ [red]User with email '{student_email}' not found.[/red]")
                    raise typer.Exit(code=1)

                # Resolve student profile to get university student ID
                statement = select(Student).where(Student.user_id == user.id)
                result = await session.exec(statement)
                student = result.first()

                if not student:
                    console.print(f"❌ [red]Student profile for '{student_email}' not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Assign president
                role = await admin_service.assign_president(
                    session=session,
                    org=org,
                    student_id=student.student_id
                )
                
                console.print(f"✅ [green]Assigned president:[/green]")
                console.print(f"   Organization: [magenta]{org.name}[/magenta]")
                console.print(f"   Student: [cyan]{user.name}[/cyan] ({user.email})")
                
            except ValidationError as e:
                console.print(f"❌ [red]Validation error:[/red] {str(e)}")
                raise typer.Exit(code=1)
            except NotFoundError as e:
                console.print(f"❌ [red]Not found:[/red] {str(e)}")
                raise typer.Exit(code=1)
            except Exception as e:
                console.print(f"❌ [red]Unexpected error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_assign())


@app.command("remove")
def remove_president(
    org_id: int = typer.Option(..., "--org-id", "-o", help="Organization ID"),
):
    """
    Remove the president from an organization.
    
    Example:
        admin president remove --org-id 1
    """
    async def _remove():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Find president role
                statement = (
                    select(OrganizationRole)
                    .options(
                        selectinload(OrganizationRole.student)
                        .selectinload(Student.user)
                    )
                    .where(
                        OrganizationRole.org_id == org.id,
                        OrganizationRole.role == OrgRole.PRESIDENT,
                        OrganizationRole.is_active == True
                    )
                )
                result = await session.exec(statement)
                role = result.first()
                
                if not role:
                    console.print(f"[yellow]Organization '{org.name}' has no active president.[/yellow]")
                    return
                
                # Deactivate the role
                role.is_active = False
                session.add(role)
                await session.commit()
                
                console.print(f"✅ [green]Removed president:[/green]")
                console.print(f"   Organization: [magenta]{org.name}[/magenta]")
                console.print(f"   Former president: [dim]{role.student.user.name}[/dim]")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_remove())


@app.command("list")
def list_presidents():
    """
    List all organizations with their presidents.
    
    Example:
        admin president list
    """
    async def _list():
        async for session in get_cli_session():
            try:
                # Get all active organizations
                statement = (
                    select(Organization)
                    .where(Organization.is_active == True)
                    .order_by(Organization.name)
                )
                result = await session.exec(statement)
                orgs = result.all()
                
                if not orgs:
                    console.print("[yellow]No active organizations found.[/yellow]")
                    return
                
                # Create table
                table = Table(title="Organizations & Presidents")
                table.add_column("Org ID", style="cyan", justify="right")
                table.add_column("Organization", style="magenta")
                table.add_column("President", style="green")
                table.add_column("Email", style="white")
                
                for org in orgs:
                    try:
                        president_info = await admin_service.get_president_with_details(session, org.id)
                        table.add_row(
                            str(org.id),
                            org.name,
                            president_info.name,
                            president_info.email
                        )
                    except NotFoundError:
                        table.add_row(
                            str(org.id),
                            org.name,
                            "[dim]No president[/dim]",
                            "[dim]—[/dim]"
                        )
                
                console.print(table)
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_list())


@app.command("show")
def show_president(
    org_id: int = typer.Argument(..., help="Organization ID"),
):
    """
    Show detailed information about an organization's president.
    
    Example:
        admin president show 1
    """
    async def _show():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Get president info
                try:
                    president_info = await admin_service.get_president_with_details(session, org.id)
                    
                    console.print(f"\n[bold]President Information[/bold]")
                    console.print(f"  Organization: [magenta]{org.name}[/magenta]")
                    console.print(f"  President: [green]{president_info.name}[/green]")
                    console.print(f"  Email: {president_info.email}")
                    console.print(f"  Student ID: {president_info.student_id}")
                    console.print(f"  Role ID: {president_info.role_id}")
                    console.print()
                    
                except NotFoundError:
                    console.print(f"\n[yellow]Organization '{org.name}' has no president assigned.[/yellow]\n")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_show())
