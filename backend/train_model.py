import os
import pandas as pd
import numpy as np
import tensorflow as tf
from tensorflow.keras.models import Sequential
from tensorflow.keras.layers import LSTM, Dense, Dropout
from tensorflow.keras.callbacks import EarlyStopping

HISTORY_CSV = os.path.join(os.path.dirname(__file__), "../data/history.csv")
MODEL_PATH = os.path.join(os.path.dirname(__file__), "model.keras")
SEQUENCE_LENGTH = 5

def create_sequences(data, seq_length, augment=True):
    X = []
    y = []
    # Features: lat, lon, speed, heading
    features = data[['lat', 'lon', 'speed', 'heading']].values
    # Target: time_to_next_stop
    targets = data['time_to_next_stop'].values
    
    for i in range(len(data) - seq_length):
        seq = features[i:(i + seq_length)].copy()
        
        # Resiliency Augmentation: Simulate jitter/missing steps
        if augment and np.random.random() < 0.3:
            # Randomly zero out 1 or 2 steps in the middle of the sequence
            drop_idx = np.random.choice(range(seq_length-1), size=np.random.randint(1, 3))
            seq[drop_idx] = 0
            
        X.append(seq)
        y.append(targets[i + seq_length])
        
    return np.array(X), np.array(y)

def train():
    if not os.path.exists(HISTORY_CSV):
        print(f"Error: {HISTORY_CSV} not found. Please run generate_history.py first.")
        return

    print(f"Loading data from {HISTORY_CSV}...")
    df = pd.read_csv(HISTORY_CSV)
    
    # Filter out missing or invalid data
    df = df[df['time_to_next_stop'] >= 0]
    
    X_list, y_list = [], []
    
    print("Preparing sequences...")
    for bus_id, group in df.groupby('bus_id'):
        group = group.sort_values('timestamp')
        if len(group) > SEQUENCE_LENGTH:
            X_b, y_b = create_sequences(group, SEQUENCE_LENGTH)
            X_list.append(X_b)
            y_list.append(y_b)
            
    if not X_list:
        print("Not enough data to train.")
        return

    X = np.concatenate(X_list)
    y = np.concatenate(y_list)
    
    print(f"Dataset shape: X={X.shape}, y={y.shape}")

    # Build LSTM model
    model = Sequential([
        LSTM(64, activation='relu', return_sequences=True, input_shape=(X.shape[1], X.shape[2])),
        Dropout(0.2),
        LSTM(32, activation='relu'),
        Dropout(0.2),
        Dense(16, activation='relu'),
        Dense(1, activation='linear')
    ])
    
    model.compile(optimizer='adam', loss='mse', metrics=['mae'])
    
    print("Training model...")
    early_stop = EarlyStopping(monitor='val_loss', patience=3, restore_best_weights=True)
    
    model.fit(
        X, y,
        epochs=10,
        batch_size=64,
        validation_split=0.2,
        callbacks=[early_stop]
    )
    
    model.save(MODEL_PATH)
    print(f"Model saved to {MODEL_PATH}")

if __name__ == "__main__":
    train()
