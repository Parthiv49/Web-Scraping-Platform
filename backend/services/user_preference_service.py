"""
User Preference Service
Handles user preferences for element selection quality and strategies
"""

import json
import os
import logging
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, asdict, field
from enum import Enum
from pathlib import Path

logger = logging.getLogger(__name__)

class QualityPreference(Enum):
    """User preference for selection quality"""
    SPEED = "speed"           # Fast selection, may be less precise
    ACCURACY = "accuracy"     # Most accurate selection, may be slower
    BALANCED = "balanced"     # Good balance of speed and accuracy
    CUSTOM = "custom"         # User-defined custom preferences

class StrategyPreference(Enum):
    """User preference for selection strategy"""
    AUTOMATIC = "automatic"   # System chooses best strategy
    MANUAL = "manual"         # User manually selects strategy
    PREFERRED = "preferred"   # Use user's preferred strategy

@dataclass
class UserPreferences:
    """User preferences for element selection"""
    user_id: str = "default"
    
    # Quality preferences
    quality_preference: QualityPreference = QualityPreference.BALANCED
    preferred_strategies: List[str] = field(default_factory=lambda: ["unique_id", "semantic_class", "data_attribute"])
    
    # Selection behavior
    auto_select_best: bool = True
    show_quality_warnings: bool = True
    require_unique_selectors: bool = True
    
    # Advanced settings
    min_confidence_threshold: float = 0.6
    max_selector_options: int = 5
    enable_visual_context: bool = True
    enable_sibling_analysis: bool = True
    enable_parent_context: bool = True
    
    # Event handling preferences
    prefer_event_aware_selectors: bool = True
    test_event_reliability: bool = True
    handle_special_elements: bool = True
    event_timeout: int = 5000
    enable_event_simulation: bool = True
    prefer_event_testing: bool = True
    
    # Custom strategy weights
    strategy_weights: Dict[str, float] = field(default_factory=dict)
    
    # Last used settings
    last_used_strategy: Optional[str] = None
    last_used_url_pattern: Optional[str] = None
    
    def __post_init__(self):
        """Initialize default strategy weights if not set"""
        if not self.strategy_weights:
            self.strategy_weights = {
                "unique_id": 1.0,
                "semantic_class": 0.9,
                "data_attribute": 0.8,
                "context_aware": 0.7,
                "xpath_precise": 0.6,
                "visual_position": 0.5
            }

class UserPreferenceService:
    """Service for managing user preferences"""
    
    def __init__(self, storage_path: str = "user_preferences.json"):
        self.storage_path = Path(storage_path)
        self.preferences: Dict[str, UserPreferences] = {}
        self._load_preferences()

    def get_user_preferences(self, user_id: str = "default") -> UserPreferences:
        """Get preferences for a specific user"""
        if user_id not in self.preferences:
            self.preferences[user_id] = UserPreferences(user_id=user_id)
        return self.preferences[user_id]

    def update_user_preferences(self, user_id: str, updates: Dict[str, Any]) -> UserPreferences:
        """Update user preferences"""
        preferences = self.get_user_preferences(user_id)
        
        # Update preferences
        for key, value in updates.items():
            if hasattr(preferences, key):
                setattr(preferences, key, value)
        
        # Save preferences
        self._save_preferences()
        
        logger.info(f"Updated preferences for user {user_id}")
        return preferences

    def set_quality_preference(self, user_id: str, quality_preference: QualityPreference) -> UserPreferences:
        """Set quality preference for user"""
        preferences = self.get_user_preferences(user_id)
        preferences.quality_preference = quality_preference
        
        # Apply quality preference presets
        self._apply_quality_preset(preferences, quality_preference)
        
        self._save_preferences()
        return preferences

    def set_strategy_preference(self, user_id: str, strategy: str) -> UserPreferences:
        """Set preferred selection strategy"""
        preferences = self.get_user_preferences(user_id)
        preferences.last_used_strategy = strategy
        
        # Add to preferred strategies if not already there
        if strategy not in preferences.preferred_strategies:
            preferences.preferred_strategies.append(strategy)
        
        self._save_preferences()
        return preferences

    def _apply_quality_preset(self, preferences: UserPreferences, quality_preference: QualityPreference):
        """Apply quality preference presets"""
        if quality_preference == QualityPreference.SPEED:
            # Speed: Lower thresholds, more strategies
            preferences.min_confidence_threshold = 0.4
            preferences.max_selector_options = 8
            preferences.require_unique_selectors = False
            preferences.show_quality_warnings = False
            
        elif quality_preference == QualityPreference.ACCURACY:
            # Accuracy: Higher thresholds, fewer but better strategies
            preferences.min_confidence_threshold = 0.8
            preferences.max_selector_options = 3
            preferences.require_unique_selectors = True
            preferences.show_quality_warnings = True
            preferences.enable_visual_context = True
            preferences.enable_sibling_analysis = True
            preferences.enable_parent_context = True
            
        elif quality_preference == QualityPreference.BALANCED:
            # Balanced: Default settings
            preferences.min_confidence_threshold = 0.6
            preferences.max_selector_options = 5
            preferences.require_unique_selectors = True
            preferences.show_quality_warnings = True

    def get_optimized_strategy_weights(self, user_id: str) -> Dict[str, float]:
        """Get optimized strategy weights based on user preferences"""
        preferences = self.get_user_preferences(user_id)
        
        # Start with base weights
        weights = preferences.strategy_weights.copy()
        
        # Apply quality preference adjustments
        if preferences.quality_preference == QualityPreference.SPEED:
            # Favor faster strategies
            weights["unique_id"] *= 1.2
            weights["semantic_class"] *= 1.1
            weights["data_attribute"] *= 1.1
            weights["xpath_precise"] *= 0.8
            weights["visual_position"] *= 0.9
            
        elif preferences.quality_preference == QualityPreference.ACCURACY:
            # Favor more accurate strategies
            weights["unique_id"] *= 1.3
            weights["context_aware"] *= 1.2
            weights["xpath_precise"] *= 1.1
            weights["semantic_class"] *= 1.0
            weights["data_attribute"] *= 1.0
            
        # Boost preferred strategies
        for strategy in preferences.preferred_strategies:
            if strategy in weights:
                weights[strategy] *= 1.1
        
        # Apply last used strategy boost
        if preferences.last_used_strategy and preferences.last_used_strategy in weights:
            weights[preferences.last_used_strategy] *= 1.05
        
        return weights

    def should_warn_about_quality(self, user_id: str, quality_score: float) -> bool:
        """Determine if user should be warned about low quality"""
        preferences = self.get_user_preferences(user_id)
        
        if not preferences.show_quality_warnings:
            return False
        
        threshold = preferences.min_confidence_threshold
        
        return quality_score < threshold

    def get_recommended_strategies(self, user_id: str, available_strategies: List[str]) -> List[str]:
        """Get recommended strategies based on user preferences"""
        preferences = self.get_user_preferences(user_id)
        weights = self.get_optimized_strategy_weights(user_id)
        
        # Filter to available strategies and sort by weight
        recommended = []
        for strategy in available_strategies:
            if strategy in weights:
                recommended.append((strategy, weights[strategy]))
        
        # Sort by weight descending
        recommended.sort(key=lambda x: x[1], reverse=True)
        
        # Return strategy names only
        return [strategy for strategy, weight in recommended]

    def analyze_selection_quality(self, user_id: str, quality_score: float, strategy: str) -> Dict[str, Any]:
        """Analyze selection quality and provide user-specific feedback"""
        preferences = self.get_user_preferences(user_id)
        
        feedback = {
            "quality_level": self._get_quality_level(quality_score),
            "meets_threshold": quality_score >= preferences.min_confidence_threshold,
            "strategy_effectiveness": self._get_strategy_effectiveness(strategy, quality_score),
            "suggestions": [],
            "warnings": []
        }
        
        # Generate suggestions based on quality and strategy
        if quality_score < 0.5:
            feedback["suggestions"].append("Consider selecting an element with more unique characteristics")
            feedback["suggestions"].append("Try using a parent element that contains the target content")
        
        if strategy in ["visual_position", "xpath_precise"] and quality_score < 0.7:
            feedback["suggestions"].append("Consider using a more stable selection strategy")
        
        # Generate warnings
        if self.should_warn_about_quality(user_id, quality_score):
            feedback["warnings"].append(f"Quality score ({quality_score:.2f}) is below your threshold ({preferences.min_confidence_threshold})")
        
        if strategy not in preferences.preferred_strategies:
            feedback["warnings"].append(f"Strategy '{strategy}' is not in your preferred strategies")
        
        return feedback

    def _get_quality_level(self, quality_score: float) -> str:
        """Get quality level description"""
        if quality_score >= 0.9:
            return "excellent"
        elif quality_score >= 0.8:
            return "very_good"
        elif quality_score >= 0.7:
            return "good"
        elif quality_score >= 0.6:
            return "moderate"
        elif quality_score >= 0.4:
            return "poor"
        else:
            return "very_poor"

    def _get_strategy_effectiveness(self, strategy: str, quality_score: float) -> str:
        """Get strategy effectiveness rating"""
        base_effectiveness = {
            "unique_id": 0.9,
            "semantic_class": 0.8,
            "data_attribute": 0.8,
            "context_aware": 0.7,
            "xpath_precise": 0.6,
            "visual_position": 0.5
        }
        
        base_score = base_effectiveness.get(strategy, 0.5)
        
        if quality_score >= base_score + 0.1:
            return "excellent"
        elif quality_score >= base_score - 0.1:
            return "good"
        elif quality_score >= base_score - 0.3:
            return "moderate"
        else:
            return "poor"

    def save_user_selection_history(self, user_id: str, selection_data: Dict[str, Any]):
        """Save user selection history for learning"""
        preferences = self.get_user_preferences(user_id)
        
        # Initialize history if not exists
        if not hasattr(preferences, 'selection_history'):
            preferences.selection_history = []
        
        # Add selection data to history
        selection_record = {
            "timestamp": "2026-02-09T11:09:00Z",  # Current timestamp
            "url_pattern": selection_data.get("url_pattern"),
            "strategy_used": selection_data.get("strategy"),
            "quality_score": selection_data.get("quality_score"),
            "success": selection_data.get("success", True),
            "element_type": selection_data.get("element_type"),
            "content_type": selection_data.get("content_type")
        }
        
        preferences.selection_history.append(selection_record)
        
        # Keep only last 50 records
        if len(preferences.selection_history) > 50:
            preferences.selection_history = preferences.selection_history[-50:]
        
        self._save_preferences()

    def get_user_insights(self, user_id: str) -> Dict[str, Any]:
        """Get insights about user's selection patterns"""
        preferences = self.get_user_preferences(user_id)
        
        insights = {
            "preferred_strategies": preferences.preferred_strategies,
            "success_rate": 0.0,
            "common_element_types": [],
            "quality_trend": "stable",
            "suggestions": []
        }
        
        # Analyze selection history if available
        if hasattr(preferences, 'selection_history') and preferences.selection_history:
            history = preferences.selection_history
            
            # Calculate success rate
            successful_selections = [h for h in history if h.get("success", True)]
            insights["success_rate"] = len(successful_selections) / len(history)
            
            # Find common element types
            element_types = [h.get("element_type") for h in history if h.get("element_type")]
            if element_types:
                from collections import Counter
                type_counts = Counter(element_types)
                insights["common_element_types"] = [item for item, count in type_counts.most_common(3)]
            
            # Analyze quality trend
            recent_qualities = [h.get("quality_score", 0.5) for h in history[-10:]]
            if len(recent_qualities) >= 5:
                avg_recent = sum(recent_qualities) / len(recent_qualities)
                avg_older = sum(recent_qualities[:-5]) / len(recent_qualities[:-5])
                
                if avg_recent > avg_older + 0.1:
                    insights["quality_trend"] = "improving"
                elif avg_recent < avg_older - 0.1:
                    insights["quality_trend"] = "declining"
        
        # Generate personalized suggestions
        if insights["success_rate"] < 0.8:
            insights["suggestions"].append("Consider using more stable selection strategies")
        
        if "visual_position" in preferences.preferred_strategies:
            insights["suggestions"].append("Visual positioning may be less reliable on responsive sites")
        
        if insights["quality_trend"] == "declining":
            insights["suggestions"].append("Review your selection patterns for consistency")
        
        return insights

    def _load_preferences(self):
        """Load preferences from storage"""
        try:
            if self.storage_path.exists():
                with open(self.storage_path, 'r') as f:
                    data = json.load(f)
                    
                    for user_id, user_data in data.items():
                        # Convert dict back to UserPreferences object
                        user_prefs = UserPreferences(**user_data)
                        self.preferences[user_id] = user_prefs
                        
                logger.info(f"Loaded preferences for {len(self.preferences)} users")
            else:
                logger.info("No preferences file found, using defaults")
        except Exception as e:
            logger.error(f"Error loading preferences: {e}")

    def _save_preferences(self):
        """Save preferences to storage"""
        try:
            # Convert UserPreferences objects to dicts
            data = {}
            for user_id, preferences in self.preferences.items():
                data[user_id] = asdict(preferences)
            
            with open(self.storage_path, 'w') as f:
                json.dump(data, f, indent=2)
                
            logger.info(f"Saved preferences for {len(self.preferences)} users")
        except Exception as e:
            logger.error(f"Error saving preferences: {e}")

# Global instance
user_preference_service = UserPreferenceService()

# Convenience functions for easy access
def get_user_preferences(user_id: str = "default") -> UserPreferences:
    """Get user preferences"""
    return user_preference_service.get_user_preferences(user_id)

def update_user_preferences(user_id: str, updates: Dict[str, Any]) -> UserPreferences:
    """Update user preferences"""
    return user_preference_service.update_user_preferences(user_id, updates)

def set_quality_preference(user_id: str, quality_preference: QualityPreference) -> UserPreferences:
    """Set quality preference"""
    return user_preference_service.set_quality_preference(user_id, quality_preference)

def set_strategy_preference(user_id: str, strategy: str) -> UserPreferences:
    """Set strategy preference"""
    return user_preference_service.set_strategy_preference(user_id, strategy)