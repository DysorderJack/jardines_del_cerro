from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from database import get_db
from models import AssemblyVote
from schemas import VoteCreate
from services.audit_service import record_audit

router = APIRouter(prefix="/api/assembly", tags=["Asambleas & Quórum Legal (Ley 5038)"])

@router.get("/votes")
def get_assembly_votes(db: Session = Depends(get_db)):
    """Retorna los votos registrados en el orden del día de la asamblea."""
    votes = db.query(AssemblyVote).all()
    return [
        {
            "id": v.id,
            "userId": v.user_id,
            "unit": v.unit,
            "pointId": v.point_id,
            "option": v.option,
            "aliquot": v.aliquot
        }
        for v in votes
    ]

@router.post("/vote")
def cast_vote(payload: VoteCreate, request: Request, db: Session = Depends(get_db)):
    """
    Registra el voto ponderado por la alícuota indivisa del propietario según Ley 5038.
    """
    # Verificar si ya votó en este punto
    existing = db.query(AssemblyVote).filter(
        AssemblyVote.unit == payload.unit,
        AssemblyVote.point_id == payload.point_id
    ).first()

    if existing:
        prev_opt = existing.option
        existing.option = payload.option
        record_audit(
            db=db,
            module="ASAMBLEAS",
            action="VOTE_UPDATED",
            summary=f"Voto actualizado en punto {payload.point_id} por Unidad {payload.unit}: {prev_opt} -> {payload.option}",
            request=request,
            entity_type="AssemblyVote",
            entity_id=existing.id,
            before_data={"option": prev_opt, "aliquot": payload.aliquot},
            after_data={"option": payload.option, "aliquot": payload.aliquot},
            severity="INFO",
        )
        db.commit()
        return {
            "success": True,
            "message": f"Voto actualizado a '{payload.option}' con alícuota de {payload.aliquot}."
        }

    vote_id = f"vote-{payload.unit}-{payload.point_id}"
    new_vote = AssemblyVote(
        id=vote_id,
        user_id=payload.user_id,
        unit=payload.unit,
        point_id=payload.point_id,
        option=payload.option,
        aliquot=payload.aliquot
    )
    db.add(new_vote)
    record_audit(
        db=db,
        module="ASAMBLEAS",
        action="VOTE_CAST",
        summary=f"Voto ponderado registrado en punto {payload.point_id} por Unidad {payload.unit}: '{payload.option}' ({payload.aliquot})",
        request=request,
        entity_type="AssemblyVote",
        entity_id=vote_id,
        after_data={"point_id": payload.point_id, "option": payload.option, "aliquot": payload.aliquot},
        severity="INFO",
    )
    db.commit()

    return {
        "success": True,
        "message": f"Voto registrado exitosamente con alícuota de {payload.aliquot}."
    }
